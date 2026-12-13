"""Fetch a page, pull out the watched part, and decide whether it changed."""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from autokit.http import Disallowed, PoliteClient
from selectolax.lexbor import LexborHTMLParser
from sqlalchemy.ext.asyncio import AsyncSession

from pagewatch.models import PricePoint, Watch, WatchStatus, utcnow
from pagewatch.prices import Price, parse_price

log = logging.getLogger(__name__)

# After this many failed checks in a row the watch is set aside as broken and the
# chat is told, instead of failing quietly every hour forever.
MAX_FAILURES = 5
MAX_TEXT = 500


class CheckError(Exception):
    """A failure worth telling the user about, in words they can act on."""


@dataclass(frozen=True, slots=True)
class Snapshot:
    text: str
    price: Price | None
    # The page title, used to name a new watch.
    title: str = ""


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one check found. `changed` is never true on the first check of a watch."""

    watch_id: int
    changed: bool = False
    before: Snapshot | None = None
    after: Snapshot | None = None
    error: str | None = None
    broke: bool = False


def extract(html: str, selector: str) -> str:
    """The watched text: the selector's text, or the page title without a selector."""
    tree = LexborHTMLParser(html)
    node = tree.css_first(selector) if selector else tree.css_first("title")
    if node is None:
        raise CheckError(
            f"Nothing on the page matches {selector!r}." if selector else "The page has no title."
        )
    text = " ".join(node.text(separator=" ").split())
    if not text:
        raise CheckError(f"{selector or 'The title'} is on the page but empty.")
    return text[:MAX_TEXT]


async def snapshot(http: PoliteClient, url: str, selector: str) -> Snapshot:
    """Fetch the page once and read the watched part. Raises CheckError with a reason."""
    try:
        response = await http.get(url, follow_redirects=True)
    except Disallowed as exc:
        raise CheckError("The site's robots.txt asks bots not to read this page.") from exc
    except httpx.TimeoutException as exc:
        raise CheckError("The page took too long to answer.") from exc
    except httpx.HTTPError as exc:
        raise CheckError(f"Could not reach the page ({type(exc).__name__}).") from exc

    if response.status_code == 404:
        raise CheckError("The page is gone (404).")
    if response.status_code >= 400:
        raise CheckError(f"The page answered with HTTP {response.status_code}.")
    if "html" not in response.headers.get("content-type", "text/html"):
        raise CheckError("That address is not a web page.")

    text = extract(response.text, selector)
    title_node = LexborHTMLParser(response.text).css_first("title")
    title = " ".join(title_node.text().split())[:120] if title_node else ""
    return Snapshot(text=text, price=parse_price(text), title=title)


def next_check(watch: Watch, now: datetime, rng: random.Random | None = None) -> datetime:
    """The interval plus up to 10% jitter, so watches added together do not stay in step."""
    jitter = (rng or random).uniform(0, 0.1) * watch.interval_minutes
    return now + timedelta(minutes=watch.interval_minutes + jitter)


async def check(
    session: AsyncSession,
    http: PoliteClient,
    watch: Watch,
    *,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> Outcome:
    """Check one persisted watch and update it in place. The caller commits."""
    now = now or utcnow()
    watch.last_checked_at = now
    watch.next_check_at = next_check(watch, now, rng)

    try:
        current = await snapshot(http, watch.url, watch.selector)
    except CheckError as exc:
        watch.failures += 1
        watch.last_error = str(exc)
        broke = watch.failures >= MAX_FAILURES and watch.status is WatchStatus.ACTIVE
        if broke:
            watch.status = WatchStatus.BROKEN
        log.info("check failed for watch %s: %s", watch.id, exc)
        return Outcome(watch_id=watch.id, error=str(exc), broke=broke)

    watch.failures = 0
    watch.last_error = None
    before = (
        Snapshot(
            watch.last_text,
            Price(watch.last_price, watch.currency) if watch.last_price is not None else None,
        )
        if watch.last_text is not None
        else None
    )

    # With a price, only the amount counts: a shop rewording "Now only" is not a change.
    if before is None:
        changed = False
    elif before.price and current.price:
        changed = before.price.amount != current.price.amount
    else:
        changed = before.text != current.text

    if before is None or changed:
        watch.last_text = current.text
        if current.price:
            watch.last_price = current.price.amount
            watch.currency = current.price.currency or watch.currency
            session.add(PricePoint(watch_id=watch.id, amount=current.price.amount, at=now))
        if changed:
            watch.last_changed_at = now

    return Outcome(watch_id=watch.id, changed=changed, before=before, after=current)
