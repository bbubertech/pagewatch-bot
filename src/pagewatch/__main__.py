"""Run the bot with long polling: python -m pagewatch"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Iterator

import uvicorn
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from autokit.http import PoliteClient

from pagewatch import __version__
from pagewatch.api import create_app
from pagewatch.bot import build_dispatcher
from pagewatch.config import get_settings
from pagewatch.db import make_engine, make_sessionmaker
from pagewatch.scheduler import ChatGone, Notify, Scheduler


class EmbeddedServer(uvicorn.Server):
    """Uvicorn without its own signal handling: polling owns Ctrl+C and SIGTERM here."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def telegram_notify(bot: Bot) -> Notify:
    async def send(chat_id: int, text: str) -> None:
        for _ in range(3):
            try:
                await bot.send_message(chat_id, text, disable_web_page_preview=True)
                return
            except TelegramRetryAfter as exc:
                # Telegram's flood control says how long to wait; respect it.
                await asyncio.sleep(exc.retry_after)
            except TelegramForbiddenError as exc:
                raise ChatGone(chat_id) from exc

    return send


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN is not set. Get one from @BotFather and put it in .env.")

    engine = make_engine(settings.database_url)
    sessions = make_sessionmaker(engine)
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    user_agent = f"pagewatch/{__version__} (+https://github.com/bbubertech/pagewatch-bot)"
    async with PoliteClient(user_agent=user_agent) as http:
        dp = build_dispatcher(sessions, http, settings)
        scheduler = Scheduler(
            sessions, http, telegram_notify(bot), concurrency=settings.check_concurrency
        )
        stop = asyncio.Event()
        tasks = [asyncio.create_task(scheduler.run_forever(stop))]
        api = None
        if settings.admin_token:
            config = uvicorn.Config(
                create_app(sessions, settings.admin_token, scheduler),
                host=settings.api_host,
                port=settings.api_port,
                log_level=settings.log_level.lower(),
            )
            api = EmbeddedServer(config)
            tasks.append(asyncio.create_task(api.serve()))
        try:
            await dp.start_polling(bot)
        finally:
            stop.set()
            if api:
                api.should_exit = True
            await asyncio.gather(*tasks)
            await bot.session.close()
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
