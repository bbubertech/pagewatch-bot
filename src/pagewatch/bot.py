"""Telegram side: commands, the add-a-watch conversation and the inline buttons."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from html import escape
from typing import Any

from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
)
from autokit.http import PoliteClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.checker import CheckError, Snapshot, snapshot
from pagewatch.config import Settings
from pagewatch.formatting import current_value, every, history_message, watch_line
from pagewatch.models import WatchStatus
from pagewatch.prices import Price
from pagewatch.service import WatchError, Watches
from pagewatch.urls import BadUrl, clean_url

HELP = (
    "Send me a link and I will tell you when the page changes.\n\n"
    "To watch one part of it, like the price, add a CSS selector after the link:\n"
    "<code>/watch https://shop.example/kettle .price</code>\n\n"
    "/list shows what you watch, with buttons to pause or remove.\n"
    "/history 3 shows how the price of watch 3 moved.\n"
    "/every 3 6h checks watch 3 every six hours."
)

URL_RE = re.compile(r"(?:https?://)?[\w-]+(?:\.[\w-]+)+\S*", re.IGNORECASE)


class AddWatch(StatesGroup):
    selector = State()
    confirm = State()


class WatchAction(CallbackData, prefix="w"):
    action: str
    id: int


class Confirm(CallbackData, prefix="add"):
    ok: bool


class DbSession(BaseMiddleware):
    """One database session per update, committed when the handler finishes cleanly."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self.sessions = sessions
        self.settings = settings

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.sessions() as session:
            data["watches"] = Watches(session, self.settings)
            result = await handler(event, data)
            await session.commit()
            return result


def parse_interval(text: str) -> int | None:
    """'30m', '6h', '2d' or plain minutes."""
    match = re.fullmatch(r"(\d+)\s*([mhd]?)", text.strip().lower())
    if not match:
        return None
    value, unit = int(match.group(1)), match.group(2) or "m"
    return value * {"m": 1, "h": 60, "d": 1440}[unit]


def list_keyboard(rows: list[tuple[int, WatchStatus]]) -> InlineKeyboardMarkup:
    buttons = []
    for watch_id, status in rows:
        toggle = "Resume" if status is not WatchStatus.ACTIVE else "Pause"
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"{toggle} {watch_id}",
                    callback_data=WatchAction(action=toggle.lower(), id=watch_id).pack(),
                ),
                InlineKeyboardButton(
                    text=f"Remove {watch_id}",
                    callback_data=WatchAction(action="remove", id=watch_id).pack(),
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def build_router(http: PoliteClient) -> Router:
    router = Router()

    @router.message(CommandStart())
    @router.message(Command("help"))
    async def start(message: Message, watches: Watches) -> None:
        assert message.chat
        await watches.ensure_chat(
            message.chat.id, message.from_user.username if message.from_user else None
        )
        await message.answer(HELP)

    async def begin(
        message: Message, state: FSMContext, url_text: str, selector: str | None
    ) -> None:
        try:
            url = clean_url(url_text)
        except BadUrl as exc:
            await message.answer(str(exc))
            return
        await state.update_data(url=url)
        if selector is None:
            await state.set_state(AddWatch.selector)
            await message.answer(
                "Which part of the page? Send a CSS selector such as <code>.price</code>, "
                "or send <code>-</code> to watch the page title.",
            )
            return
        await preview(message, state, selector)

    async def preview(message: Message, state: FSMContext, selector: str) -> None:
        data = await state.get_data()
        await message.answer("Checking the page…")
        try:
            snap = await snapshot(http, data["url"], selector)
        except CheckError as exc:
            await state.clear()
            await message.answer(f"I could not read it: {escape(str(exc))}")
            return
        await state.update_data(
            selector=selector,
            text=snap.text,
            title=snap.title,
            amount=str(snap.price.amount) if snap.price else None,
            currency=snap.price.currency if snap.price else None,
        )
        await state.set_state(AddWatch.confirm)
        found = snap.price.format() if snap.price else snap.text
        kind = "a price" if snap.price else "this text"
        await message.answer(
            f"I found {kind}: <b>{escape(found)}</b>\nWatch it and tell you when it changes?",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Watch it", callback_data=Confirm(ok=True).pack()
                        ),
                        InlineKeyboardButton(text="Cancel", callback_data=Confirm(ok=False).pack()),
                    ]
                ]
            ),
        )

    @router.message(Command("watch"))
    async def watch_command(message: Message, command: CommandObject, state: FSMContext) -> None:
        parts = (command.args or "").split(maxsplit=1)
        if not parts:
            await message.answer(
                "Send it like this: <code>/watch https://shop.example .price</code>"
            )
            return
        await begin(message, state, parts[0], parts[1] if len(parts) > 1 else None)

    @router.message(AddWatch.selector, F.text)
    async def got_selector(message: Message, state: FSMContext) -> None:
        text = (message.text or "").strip()
        await preview(message, state, "" if text == "-" else text)

    @router.callback_query(AddWatch.confirm, Confirm.filter())
    async def confirmed(
        query: CallbackQuery, callback_data: Confirm, state: FSMContext, watches: Watches
    ) -> None:
        data = await state.get_data()
        await state.clear()
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        if not callback_data.ok:
            await message.edit_text("Cancelled.")
            await query.answer()
            return

        first = Snapshot(
            text=data["text"],
            title=data.get("title", ""),
            price=Price(Decimal(data["amount"]), data.get("currency"))
            if data.get("amount")
            else None,
        )
        await watches.ensure_chat(message.chat.id, query.from_user.username)
        try:
            watch = await watches.add(message.chat.id, data["url"], data["selector"], first)
        except WatchError as exc:
            await message.edit_text(escape(str(exc)))
            await query.answer()
            return
        await message.edit_text(
            f"Watching <b>{escape(watch.label)}</b>, {every(watch.interval_minutes)}.\n"
            f"Now: {escape(current_value(watch))}"
        )
        await query.answer("Added")

    @router.message(Command("list"))
    async def list_watches(message: Message, watches: Watches) -> None:
        rows = await watches.for_chat(message.chat.id)
        if not rows:
            await message.answer("You are not watching anything yet. Send me a link to start.")
            return
        await message.answer(
            "\n\n".join(watch_line(w) for w in rows),
            reply_markup=list_keyboard([(w.id, w.status) for w in rows]),
            disable_web_page_preview=True,
        )

    @router.callback_query(WatchAction.filter())
    async def act(query: CallbackQuery, callback_data: WatchAction, watches: Watches) -> None:
        message = query.message
        if not isinstance(message, Message):
            await query.answer()
            return
        chat_id = message.chat.id
        try:
            if callback_data.action == "remove":
                label = await watches.remove(chat_id, callback_data.id)
                note = f"Removed {label}"
            else:
                status = (
                    WatchStatus.PAUSED if callback_data.action == "pause" else WatchStatus.ACTIVE
                )
                watch = await watches.set_status(chat_id, callback_data.id, status)
                note = f"{'Paused' if status is WatchStatus.PAUSED else 'Resumed'} {watch.label}"
        except WatchError as exc:
            await query.answer(str(exc), show_alert=True)
            return
        await watches.session.flush()
        rows = await watches.for_chat(chat_id)
        if rows:
            await message.edit_text(
                "\n\n".join(watch_line(w) for w in rows),
                reply_markup=list_keyboard([(w.id, w.status) for w in rows]),
                disable_web_page_preview=True,
            )
        else:
            await message.edit_text("You are not watching anything now.")
        await query.answer(note[:200])

    @router.message(Command("history"))
    async def history(message: Message, command: CommandObject, watches: Watches) -> None:
        if not command.args or not command.args.strip().isdigit():
            await message.answer("Which one? For example <code>/history 3</code>. See /list.")
            return
        watch_id = int(command.args)
        try:
            watch = await watches.get(message.chat.id, watch_id)
            points = await watches.history(message.chat.id, watch_id)
        except WatchError as exc:
            await message.answer(escape(str(exc)))
            return
        await message.answer(history_message(watch, points))

    @router.message(Command("every"))
    async def interval(message: Message, command: CommandObject, watches: Watches) -> None:
        parts = (command.args or "").split()
        minutes = parse_interval(parts[1]) if len(parts) == 2 and parts[0].isdigit() else None
        if minutes is None:
            await message.answer("For example <code>/every 3 6h</code> (m, h or d).")
            return
        try:
            watch = await watches.set_interval(message.chat.id, int(parts[0]), minutes)
        except WatchError as exc:
            await message.answer(escape(str(exc)))
            return
        await message.answer(f"Checking {escape(watch.label)} {every(minutes)}.")

    @router.message(Command("resume"))
    async def resume(message: Message, command: CommandObject, watches: Watches) -> None:
        if not command.args or not command.args.strip().isdigit():
            await message.answer("For example <code>/resume 3</code>.")
            return
        try:
            watch = await watches.set_status(message.chat.id, int(command.args), WatchStatus.ACTIVE)
        except WatchError as exc:
            await message.answer(escape(str(exc)))
            return
        await message.answer(f"Watching {escape(watch.label)} again.")

    # A bare link, without a command, starts the same conversation as /watch.
    @router.message(F.text.regexp(URL_RE))
    async def bare_link(message: Message, state: FSMContext) -> None:
        text = (message.text or "").strip()
        parts = text.split(maxsplit=1)
        await begin(message, state, parts[0], parts[1] if len(parts) > 1 else None)

    @router.message()
    async def fallback(message: Message) -> None:
        await message.answer("Send me a link to watch, or /help.")

    return router


def build_dispatcher(
    sessions: async_sessionmaker[AsyncSession], http: PoliteClient, settings: Settings
) -> Dispatcher:
    dp = Dispatcher()
    dp.update.outer_middleware(DbSession(sessions, settings))
    dp.include_router(build_router(http))
    return dp
