from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from autokit.http import PoliteClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.checker import MAX_FAILURES
from pagewatch.models import Chat, Watch, WatchStatus
from pagewatch.scheduler import ChatGone, Scheduler

from .conftest import Handler, html, page

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


class Inbox:
    def __init__(self, gone: set[int] | None = None) -> None:
        self.sent: list[tuple[int, str]] = []
        self.gone = gone or set()

    async def __call__(self, chat_id: int, text: str) -> None:
        if chat_id in self.gone:
            raise ChatGone(chat_id)
        self.sent.append((chat_id, text))


@pytest.fixture
def inbox() -> Inbox:
    return Inbox()


@pytest.fixture
def scheduler(
    sessions: async_sessionmaker[AsyncSession], http: PoliteClient, inbox: Inbox
) -> Scheduler:
    return Scheduler(sessions, http, inbox, clock=lambda: NOW)


async def seed(sessions: async_sessionmaker[AsyncSession], **overrides: object) -> int:
    fields: dict[str, object] = {
        "url": "https://shop.test/kettle",
        "selector": ".price",
        "label": "Kettle",
        "last_text": "1.299,90 TL",
        "last_price": Decimal("1299.90"),
        "currency": "TRY",
        "next_check_at": NOW - timedelta(minutes=1),
    }
    fields.update(overrides)
    async with sessions() as s:
        chat_id = int(fields.pop("chat_id", 42))  # type: ignore[call-overload]
        if await s.get(Chat, chat_id) is None:
            s.add(Chat(id=chat_id))
        watch = Watch(chat_id=chat_id, **fields)
        s.add(watch)
        await s.commit()
        return watch.id


async def load(sessions: async_sessionmaker[AsyncSession], watch_id: int) -> Watch:
    async with sessions() as s:
        return await s.get_one(Watch, watch_id)


async def test_sends_a_message_when_the_price_drops(
    scheduler: Scheduler,
    sessions: async_sessionmaker[AsyncSession],
    site: dict[str, Handler],
    inbox: Inbox,
) -> None:
    site["/kettle"] = html(page("1.149,00 TL"))
    await seed(sessions)

    stats = await scheduler.run_once()

    assert (stats.checked, stats.changed, stats.notified) == (1, 1, 1)
    [(chat_id, text)] = inbox.sent
    assert chat_id == 42
    assert text.startswith("<b>Price dropped</b>: Kettle\ndown 11.6%, 1,299.90 → 1,149.00 TRY")
    assert '<a href="https://shop.test/kettle">Open the page</a>' in text


async def test_stays_quiet_when_nothing_changed(
    scheduler: Scheduler,
    sessions: async_sessionmaker[AsyncSession],
    site: dict[str, Handler],
    inbox: Inbox,
) -> None:
    site["/kettle"] = html(page("1.299,90 TL"))
    watch_id = await seed(sessions)

    stats = await scheduler.run_once()

    assert (stats.checked, stats.changed) == (1, 0)
    assert inbox.sent == []
    assert (await load(sessions, watch_id)).next_check_at > NOW + timedelta(minutes=59)


async def test_only_checks_active_watches_that_are_due(
    scheduler: Scheduler, sessions: async_sessionmaker[AsyncSession], site: dict[str, Handler]
) -> None:
    site["/kettle"] = html(page("1.299,90 TL"))
    for n in range(4):
        site[f"/p{n}"] = html(page("1 TL"))
    await seed(sessions, url="https://shop.test/p0")
    await seed(sessions, url="https://shop.test/p1", next_check_at=NOW + timedelta(minutes=5))
    await seed(sessions, url="https://shop.test/p2", status=WatchStatus.PAUSED)
    await seed(sessions, url="https://shop.test/p3", status=WatchStatus.BROKEN)

    stats = await scheduler.run_once()

    assert stats.checked == 1


async def test_says_once_when_a_watch_breaks(
    scheduler: Scheduler,
    sessions: async_sessionmaker[AsyncSession],
    site: dict[str, Handler],
    inbox: Inbox,
) -> None:
    site["/kettle"] = html("gone", 404)
    watch_id = await seed(sessions, failures=MAX_FAILURES - 1)

    await scheduler.run_once()
    await scheduler.run_once()

    [(_, text)] = inbox.sent
    assert text.startswith("<b>Stopped watching</b> Kettle")
    assert "The page is gone (404)." in text
    assert f"/resume {watch_id}" in text


async def test_pauses_everything_for_a_chat_that_blocked_the_bot(
    sessions: async_sessionmaker[AsyncSession], http: PoliteClient, site: dict[str, Handler]
) -> None:
    site["/kettle"] = html(page("999 TL"))
    site["/other"] = html(page("5 TL"))
    first = await seed(sessions, chat_id=7)
    second = await seed(
        sessions, chat_id=7, url="https://shop.test/other", next_check_at=NOW + timedelta(hours=1)
    )
    scheduler = Scheduler(sessions, http, Inbox(gone={7}), clock=lambda: NOW)

    await scheduler.run_once()

    assert (await load(sessions, first)).status is WatchStatus.PAUSED
    assert (await load(sessions, second)).status is WatchStatus.PAUSED


async def test_one_broken_page_does_not_hold_up_the_rest(
    scheduler: Scheduler,
    sessions: async_sessionmaker[AsyncSession],
    site: dict[str, Handler],
    inbox: Inbox,
) -> None:
    site["/kettle"] = html("down", 503)
    site["/fine"] = html(page("10 TL"))
    await seed(sessions)
    await seed(sessions, url="https://shop.test/fine", last_text="12 TL", last_price=Decimal("12"))

    stats = await scheduler.run_once()

    assert (stats.checked, stats.failed, stats.changed) == (2, 1, 1)
    assert len(inbox.sent) == 1


async def test_text_changes_are_quoted_safely(
    scheduler: Scheduler,
    sessions: async_sessionmaker[AsyncSession],
    site: dict[str, Handler],
    inbox: Inbox,
) -> None:
    site["/kettle"] = html(page("1").replace("In stock", "Back <b>soon</b> & cheap"))
    async with sessions() as s:
        s.add(Chat(id=42))
        await s.commit()
    await seed(sessions, selector=".stock", last_text="In stock", last_price=None, currency=None)

    await scheduler.run_once()

    [(_, text)] = inbox.sent
    assert "now: Back soon &amp; cheap" in text
    assert "<b>soon</b>" not in text
