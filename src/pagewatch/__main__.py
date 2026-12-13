"""Run the bot with long polling: python -m pagewatch"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from autokit.http import PoliteClient

from pagewatch import __version__
from pagewatch.bot import build_dispatcher
from pagewatch.config import get_settings
from pagewatch.db import make_engine, make_sessionmaker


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
        try:
            await dp.start_polling(bot)
        finally:
            await bot.session.close()
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
