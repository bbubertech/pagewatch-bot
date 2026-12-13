"""What a chat can do with its watches. The bot handlers stay thin and call this."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pagewatch.checker import Snapshot, next_check
from pagewatch.config import Settings
from pagewatch.models import Chat, PricePoint, Watch, WatchStatus, utcnow


class WatchError(Exception):
    """A request the bot should turn down, with a message for the user."""


class Watches:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    async def ensure_chat(self, chat_id: int, username: str | None) -> Chat:
        chat = await self.session.get(Chat, chat_id)
        if chat is None:
            chat = Chat(id=chat_id, username=username)
            self.session.add(chat)
            await self.session.flush()
        return chat

    async def add(
        self, chat_id: int, url: str, selector: str, first: Snapshot, interval: int | None = None
    ) -> Watch:
        count = await self.session.scalar(
            select(func.count()).select_from(Watch).where(Watch.chat_id == chat_id)
        )
        if (count or 0) >= self.settings.max_watches_per_chat:
            raise WatchError(
                f"You are watching {count} pages, the most allowed. Remove one with /list first."
            )
        exists = await self.session.scalar(
            select(Watch.id).where(
                Watch.chat_id == chat_id, Watch.url == url, Watch.selector == selector
            )
        )
        if exists:
            raise WatchError("You are already watching that.")

        now = utcnow()
        watch = Watch(
            chat_id=chat_id,
            url=url,
            selector=selector,
            label=(first.title or url)[:120],
            interval_minutes=max(
                interval or self.settings.default_interval_minutes,
                self.settings.min_interval_minutes,
            ),
            last_text=first.text,
            last_price=first.price.amount if first.price else None,
            currency=first.price.currency if first.price else None,
            last_checked_at=now,
        )
        # The preview was a check, so the first scheduled one is a full interval away.
        watch.next_check_at = next_check(watch, now)
        self.session.add(watch)
        await self.session.flush()
        if first.price:
            self.session.add(PricePoint(watch_id=watch.id, amount=first.price.amount, at=now))
        return watch

    async def for_chat(self, chat_id: int) -> Sequence[Watch]:
        rows = await self.session.scalars(
            select(Watch).where(Watch.chat_id == chat_id).order_by(Watch.created_at, Watch.id)
        )
        return rows.all()

    async def get(self, chat_id: int, watch_id: int) -> Watch:
        watch = await self.session.get(Watch, watch_id)
        # Someone else's watch looks exactly like a missing one.
        if watch is None or watch.chat_id != chat_id:
            raise WatchError("There is no such watch. See /list.")
        return watch

    async def set_status(self, chat_id: int, watch_id: int, status: WatchStatus) -> Watch:
        watch = await self.get(chat_id, watch_id)
        watch.status = status
        if status is WatchStatus.ACTIVE:
            watch.failures = 0
            watch.next_check_at = utcnow()
        return watch

    async def set_interval(self, chat_id: int, watch_id: int, minutes: int) -> Watch:
        if minutes < self.settings.min_interval_minutes:
            raise WatchError(
                f"The shortest interval is {self.settings.min_interval_minutes} minutes."
            )
        watch = await self.get(chat_id, watch_id)
        watch.interval_minutes = minutes
        return watch

    async def remove(self, chat_id: int, watch_id: int) -> str:
        watch = await self.get(chat_id, watch_id)
        label = watch.label
        await self.session.delete(watch)
        return label

    async def history(self, chat_id: int, watch_id: int, limit: int = 30) -> Sequence[PricePoint]:
        await self.get(chat_id, watch_id)
        rows = await self.session.scalars(
            select(PricePoint)
            .where(PricePoint.watch_id == watch_id)
            .order_by(PricePoint.at.desc())
            .limit(limit)
        )
        return list(reversed(rows.all()))
