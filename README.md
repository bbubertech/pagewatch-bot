# pagewatch-bot

A Telegram bot that watches a price, or any part of a web page, and sends you a message
when it changes.

Work in progress.

## Stack

- Python 3.12, SQLAlchemy 2 (async) with Alembic migrations, pydantic-settings
- selectolax for HTML, and the polite HTTP client from
  [py-automation-kit](https://github.com/bbubertech/py-automation-kit): robots.txt,
  per-host rate limits and retries come for free
- pytest, strict mypy and ruff on GitHub Actions
