# pagewatch-bot

A Telegram bot that watches a price, or any part of a web page, and sends you a message
when it changes.

Work in progress.

## Using it

```
you:  /watch https://shop.example/kettle .price
bot:  I found a price: 1,299.90 TRY
      Watch it and tell you when it changes?   [Watch it] [Cancel]
you:  (Watch it)
bot:  Watching Kettle | Shop, every hour.
```

A bare link works too; the bot then asks which part of the page to watch. `/list` shows
every watch with Pause and Remove buttons, `/history 3` draws how a price moved, and
`/every 3 6h` changes how often watch 3 is checked.

## Running it

```bash
cp .env.example .env        # put your BOT_TOKEN from @BotFather in it
pip install -e .
alembic upgrade head
python -m pagewatch
```

## Stack

- Python 3.12, aiogram 3 for Telegram, SQLAlchemy 2 (async) with Alembic migrations, pydantic-settings
- selectolax for HTML, and the polite HTTP client from
  [py-automation-kit](https://github.com/bbubertech/py-automation-kit): robots.txt,
  per-host rate limits and retries come for free
- pytest, strict mypy and ruff on GitHub Actions
