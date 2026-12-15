"""Find watches that are due, check them a few at a time, and send what changed."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from autokit.http import PoliteClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.checker import check
from pagewatch.formatting import broken_message, change_message
from pagewatch.models import Watch, WatchStatus, utcnow

log = logging.getLogger(__name__)

# Sends one message to a chat. Raises ChatGone when the person blocked the bot.
Notify = Callable[[int, str], Awaitable[None]]


class ChatGone(Exception):
    """The chat can no longer be messaged (blocked the bot, deleted the account)."""


@dataclass
class RunStats:
    checked: int = 0
    changed: int = 0
    failed: int = 0
    notified: int = 0
    errors: list[str] = field(default_factory=list)


class Scheduler:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        notify: Notify,
        *,
        concurrency: int = 5,
        batch: int = 100,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.sessions = sessions
        self.http = http
        self.notify = notify
        self.batch = batch
        self.clock = clock
        self._slots = asyncio.Semaphore(concurrency)
        # When the last pass finished; /health reports a checker that stopped moving.
        self.last_run_at: datetime | None = None

    async def due(self, now: datetime) -> list[int]:
        async with self.sessions() as s:
            rows = await s.scalars(
                select(Watch.id)
                .where(Watch.status == WatchStatus.ACTIVE, Watch.next_check_at <= now)
                .order_by(Watch.next_check_at)
                .limit(self.batch)
            )
            return list(rows.all())

    async def run_once(self) -> RunStats:
        """Check everything that is due right now. Returns what happened, for logs and tests."""
        now = self.clock()
        stats = RunStats()
        await asyncio.gather(
            *(self._check_one(watch_id, now, stats) for watch_id in await self.due(now))
        )
        self.last_run_at = self.clock()
        if stats.checked:
            log.info(
                "checked %d watches: %d changed, %d failed, %d messages",
                stats.checked,
                stats.changed,
                stats.failed,
                stats.notified,
            )
        return stats

    async def _check_one(self, watch_id: int, now: datetime, stats: RunStats) -> None:
        # One session per watch, so one bad page cannot roll back the others.
        async with self._slots, self.sessions() as s:
            watch = await s.get(Watch, watch_id)
            if watch is None or watch.status is not WatchStatus.ACTIVE:
                return
            try:
                outcome = await check(s, self.http, watch, now=now)
            except Exception as exc:  # A bug must not stop the loop; it is logged and retried.
                log.exception("unexpected error checking watch %s", watch_id)
                stats.errors.append(f"{watch_id}: {exc}")
                watch.next_check_at = now + timedelta(minutes=watch.interval_minutes)
                await s.commit()
                return
            await s.commit()

            stats.checked += 1
            message = None
            if outcome.changed:
                stats.changed += 1
                message = change_message(watch, outcome)
            elif outcome.error:
                stats.failed += 1
                if outcome.broke:
                    message = broken_message(watch)

            if message:
                try:
                    await self.notify(watch.chat_id, message)
                    stats.notified += 1
                except ChatGone:
                    await self._pause_chat(s, watch.chat_id)

    async def _pause_chat(self, s: AsyncSession, chat_id: int) -> None:
        """Stop checking pages for someone who can no longer hear about them."""
        await s.execute(
            update(Watch)
            .where(Watch.chat_id == chat_id, Watch.status == WatchStatus.ACTIVE)
            .values(status=WatchStatus.PAUSED)
        )
        await s.commit()
        log.info("chat %s cannot be reached; paused its watches", chat_id)

    async def run_forever(self, stop: asyncio.Event, *, idle: float = 30) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:
                log.exception("scheduler pass failed")
            # Wake up early when asked to stop; otherwise look again after a short pause.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=idle)
