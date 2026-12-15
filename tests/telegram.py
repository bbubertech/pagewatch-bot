"""A stand-in for Telegram: records what the bot sends and feeds it updates."""

from __future__ import annotations

import itertools
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageText,
    GetMe,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import CallbackQuery, Chat, Message, Update, User

BOT_USER = User(id=1000, is_bot=True, first_name="pagewatch", username="pagewatch_bot")


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self._ids = itertools.count(1)

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 - the signature aiogram defines
    ) -> Any:
        self.calls.append(method)
        if isinstance(method, GetMe):
            return BOT_USER
        if isinstance(method, SendMessage | EditMessageText):
            return Message(
                message_id=getattr(method, "message_id", None) or next(self._ids),
                date=datetime.now(UTC),
                chat=Chat(id=int(method.chat_id or 0), type="private"),
                text=method.text,
                from_user=BOT_USER,
            )
        if isinstance(method, AnswerCallbackQuery):
            return True
        return True

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes, None]:
        yield b""

    async def close(self) -> None:
        return None


class Conversation:
    """One person chatting with the bot."""

    def __init__(self, dp: Dispatcher, chat_id: int = 42, username: str = "selin") -> None:
        self.session = FakeSession()
        self.bot = Bot("42:TEST", session=self.session)
        self.dp = dp
        self.user = User(id=chat_id, is_bot=False, first_name="Selin", username=username)
        self.chat = Chat(id=chat_id, type="private")
        self._ids = itertools.count(1)

    async def say(self, text: str) -> list[str]:
        start = len(self.session.calls)
        message = Message(
            message_id=next(self._ids),
            date=datetime.now(UTC),
            chat=self.chat,
            from_user=self.user,
            text=text,
        )
        await self.dp.feed_update(self.bot, Update(update_id=next(self._ids), message=message))
        return self.texts(start)

    async def tap(self, data: str, message_id: int = 1) -> list[str]:
        start = len(self.session.calls)
        query = CallbackQuery(
            id=str(next(self._ids)),
            from_user=self.user,
            chat_instance="1",
            data=data,
            message=Message(
                message_id=message_id, date=datetime.now(UTC), chat=self.chat, text="…"
            ),
        )
        await self.dp.feed_update(self.bot, Update(update_id=next(self._ids), callback_query=query))
        return self.texts(start)

    def texts(self, start: int = 0) -> list[str]:
        out: list[str] = []
        for call in self.session.calls[start:]:
            if isinstance(call, SendMessage | EditMessageText):
                out.append(call.text or "")
            elif isinstance(call, AnswerCallbackQuery) and call.text:
                out.append(f"[alert] {call.text}" if call.show_alert else f"[toast] {call.text}")
        return out

    def last_buttons(self) -> list[tuple[str, str]]:
        for call in reversed(self.session.calls):
            markup = getattr(call, "reply_markup", None)
            if markup is not None:
                return [
                    (b.text, b.callback_data or "") for row in markup.inline_keyboard for b in row
                ]
        return []
