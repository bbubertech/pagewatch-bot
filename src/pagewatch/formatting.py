"""Text the bot sends. Everything from a web page is escaped before it goes in."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from html import escape
from urllib.parse import urlsplit

from pagewatch.checker import Outcome
from pagewatch.models import PricePoint, Watch, WatchStatus
from pagewatch.prices import Price, describe_change

BARS = "▁▂▃▄▅▆▇█"


def sparkline(values: Sequence[Decimal]) -> str:
    if not values:
        return ""
    low, high = min(values), max(values)
    if high == low:
        return BARS[3] * len(values)
    span = high - low
    return "".join(BARS[int((v - low) / span * (len(BARS) - 1))] for v in values)


def every(minutes: int) -> str:
    if minutes % 1440 == 0:
        days = minutes // 1440
        return "every day" if days == 1 else f"every {days} days"
    if minutes % 60 == 0:
        hours = minutes // 60
        return "every hour" if hours == 1 else f"every {hours} hours"
    return f"every {minutes} minutes"


def host(url: str) -> str:
    return urlsplit(url).netloc


def current_value(watch: Watch) -> str:
    if watch.last_price is not None:
        return Price(watch.last_price, watch.currency).format()
    return watch.last_text or "nothing read yet"


def watch_line(watch: Watch) -> str:
    state = {
        WatchStatus.ACTIVE: every(watch.interval_minutes),
        WatchStatus.PAUSED: "paused",
        WatchStatus.BROKEN: "stopped after repeated errors",
    }[watch.status]
    return (
        f"<b>{watch.id}.</b> {escape(watch.label)}\n"
        f"    {escape(current_value(watch))}  ·  {escape(host(watch.url))}  ·  {state}"
    )


def change_message(watch: Watch, outcome: Outcome) -> str:
    before, after = outcome.before, outcome.after
    assert before is not None and after is not None
    if before.price and after.price:
        what = escape(describe_change(before.price, after.price))
        headline = "Price dropped" if after.price.amount < before.price.amount else "Price went up"
    else:
        what = f"was: {escape(before.text)}\nnow: {escape(after.text)}"
        headline = "Changed"
    return (
        f"<b>{headline}</b>: {escape(watch.label)}\n{what}\n"
        f'<a href="{escape(watch.url, quote=True)}">Open the page</a>'
    )


def broken_message(watch: Watch) -> str:
    return (
        f"<b>Stopped watching</b> {escape(watch.label)} after several failed checks in a row.\n"
        f"Last error: {escape(watch.last_error or 'unknown')}\n"
        f"Fix the address or selector and add it again, or resume it with /resume {watch.id}."
    )


def history_message(watch: Watch, points: Sequence[PricePoint]) -> str:
    if not points:
        return f"No prices recorded for {escape(watch.label)} yet."
    amounts = [p.amount for p in points]
    low, high = min(amounts), max(amounts)
    first, last = points[0], points[-1]
    return (
        f"<b>{escape(watch.label)}</b>\n"
        f"<code>{sparkline(amounts)}</code>\n"
        f"Now {escape(Price(last.amount, watch.currency).format())}, "
        f"lowest {low:,.2f}, highest {high:,.2f}\n"
        f"{len(points)} prices since {first.at:%d %b %Y}"
    )
