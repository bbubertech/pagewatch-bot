from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from autokit.http import PoliteClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.bot import build_dispatcher, parse_interval
from pagewatch.config import Settings
from pagewatch.models import PricePoint, Watch, WatchStatus

from .conftest import Handler, html, page
from .telegram import Conversation


@pytest.fixture
async def chat(
    sessions: async_sessionmaker[AsyncSession], http: PoliteClient, site: dict[str, Handler]
) -> AsyncIterator[Conversation]:
    site["/kettle"] = html(page("1.299,90 TL"))
    dp = build_dispatcher(sessions, http, Settings(max_watches_per_chat=3))
    yield Conversation(dp)


def button(chat: Conversation, label: str) -> str:
    return next(data for text, data in chat.last_buttons() if text == label)


async def all_watches(sessions: async_sessionmaker[AsyncSession]) -> list[Watch]:
    async with sessions() as s:
        return list((await s.scalars(select(Watch).order_by(Watch.id))).all())


async def test_start_explains_how_to_use_it(chat: Conversation) -> None:
    [reply] = await chat.say("/start")
    assert "Send me a link" in reply


async def test_watch_a_price_in_one_command(
    chat: Conversation, sessions: async_sessionmaker[AsyncSession]
) -> None:
    replies = await chat.say("/watch https://shop.test/kettle .price")
    assert replies == [
        "Checking the page…",
        "I found a price: <b>1,299.90 TRY</b>\nWatch it and tell you when it changes?",
    ]

    [done, toast] = await chat.tap(button(chat, "Watch it"))

    assert done == "Watching <b>Kettle | Shop</b>, every hour.\nNow: 1,299.90 TRY"
    assert toast == "[toast] Added"
    [watch] = await all_watches(sessions)
    assert (watch.chat_id, watch.selector, watch.last_price) == (42, ".price", Decimal("1299.90"))
    assert watch.next_check_at > datetime.now(UTC) + timedelta(minutes=59)


async def test_a_bare_link_asks_which_part_to_watch(chat: Conversation) -> None:
    [question] = await chat.say("shop.test/kettle")
    assert "Which part of the page?" in question

    replies = await chat.say("-")

    assert replies[-1].startswith("I found this text: <b>Kettle | Shop</b>")


async def test_cancel_keeps_nothing(
    chat: Conversation, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await chat.say("/watch https://shop.test/kettle .price")
    [reply] = await chat.tap(button(chat, "Cancel"))
    assert reply == "Cancelled."
    assert await all_watches(sessions) == []


async def test_turns_down_local_addresses(chat: Conversation) -> None:
    [reply] = await chat.say("/watch http://127.0.0.1/admin .x")
    assert reply == "Private network addresses cannot be watched."


async def test_reports_a_selector_that_matches_nothing(chat: Conversation) -> None:
    replies = await chat.say("/watch https://shop.test/kettle .nope")
    assert replies[-1] == "I could not read it: Nothing on the page matches &#x27;.nope&#x27;."


async def test_refuses_the_same_watch_twice(chat: Conversation) -> None:
    for _ in range(2):
        await chat.say("/watch https://shop.test/kettle .price")
        replies = await chat.tap(button(chat, "Watch it"))
    assert replies == ["You are already watching that."]


async def test_list_pause_and_remove(
    chat: Conversation, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await chat.say("/watch https://shop.test/kettle .price")
    await chat.tap(button(chat, "Watch it"))
    [watch] = await all_watches(sessions)

    [listing] = await chat.say("/list")
    assert f"<b>{watch.id}.</b> Kettle | Shop" in listing
    assert "1,299.90 TRY  ·  shop.test  ·  every hour" in listing

    [edited, toast] = await chat.tap(button(chat, f"Pause {watch.id}"))
    assert "paused" in edited
    assert toast == "[toast] Paused Kettle | Shop"
    assert (await all_watches(sessions))[0].status is WatchStatus.PAUSED

    [edited, _] = await chat.tap(button(chat, f"Remove {watch.id}"))
    assert edited == "You are not watching anything now."
    assert await all_watches(sessions) == []


async def test_nobody_can_touch_another_chats_watch(
    chat: Conversation, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await chat.say("/watch https://shop.test/kettle .price")
    await chat.tap(button(chat, "Watch it"))
    [watch] = await all_watches(sessions)
    stranger = Conversation(chat.dp, chat_id=99, username="mallory")

    replies = await stranger.tap(f"w:remove:{watch.id}")

    assert replies == ["[alert] There is no such watch. See /list."]
    assert len(await all_watches(sessions)) == 1


async def test_history_draws_the_price(
    chat: Conversation, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await chat.say("/watch https://shop.test/kettle .price")
    await chat.tap(button(chat, "Watch it"))
    [watch] = await all_watches(sessions)
    async with sessions() as s:
        start = datetime(2026, 12, 1, tzinfo=UTC)
        # The price seen when the watch was added becomes the first point.
        first = await s.scalar(select(PricePoint))
        assert first is not None
        first.at = start
        for day, amount in enumerate(["1250", "1199", "1099.90"], start=1):
            s.add(PricePoint(watch_id=watch.id, amount=Decimal(amount), at=start + timedelta(day)))
        await s.commit()

    [reply] = await chat.say(f"/history {watch.id}")

    assert "<code>█▆▄▁</code>" in reply
    assert "Now 1,099.90 TRY, lowest 1,099.90, highest 1,299.90" in reply
    assert "4 prices since 01 Dec 2026" in reply


async def test_change_the_interval(chat: Conversation) -> None:
    await chat.say("/watch https://shop.test/kettle .price")
    await chat.tap(button(chat, "Watch it"))
    assert await chat.say("/every 1 6h") == ["Checking Kettle | Shop every 6 hours."]
    assert await chat.say("/every 1 5m") == ["The shortest interval is 15 minutes."]


async def test_limits_how_many_pages_a_chat_watches(
    chat: Conversation, site: dict[str, Handler]
) -> None:
    for n in range(4):
        site[f"/p{n}"] = html(page(f"{n + 1} TL"))
        await chat.say(f"/watch https://shop.test/p{n} .price")
        replies = await chat.tap(button(chat, "Watch it"))
    assert "the most allowed" in replies[0]


@pytest.mark.parametrize(
    ("text", "minutes"), [("30m", 30), ("6h", 360), ("2d", 2880), ("45", 45), ("soon", None)]
)
def test_parse_interval(text: str, minutes: int | None) -> None:
    assert parse_interval(text) == minutes
