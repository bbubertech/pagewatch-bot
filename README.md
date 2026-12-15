# pagewatch-bot

A Telegram bot that watches a price, or any part of a web page, and sends you a message
when it changes.

```
you:  /watch https://shop.example/kettle .price
bot:  I found a price: 1,299.90 TRY
      Watch it and tell you when it changes?   [Watch it] [Cancel]
you:  (Watch it)
bot:  Watching Kettle | Shop, every hour.

      … two days later …

bot:  Price dropped: Kettle | Shop
      down 11.6%, 1,299.90 → 1,149.00 TRY
      Open the page
```

## Commands

| | |
| --- | --- |
| `/watch <link> [selector]` | Watch a page, or one part of it. Without a selector the bot asks. |
| a bare link | Same as `/watch`. |
| `/list` | Everything you watch, with Pause, Resume and Remove buttons. |
| `/history 3` | How the price of watch 3 moved, as a sparkline with the low and the high. |
| `/every 3 6h` | Check watch 3 every six hours (`m`, `h` or `d`; at least 15 minutes). |
| `/resume 3` | Start a paused or stopped watch again. |

## How it works

```mermaid
flowchart LR
    T[Telegram] <-- long polling --> B[Bot handlers<br/>aiogram 3]
    B --> S[Watch service]
    S --> D[(SQLite or Postgres)]
    C[Checker loop] --> D
    C -- polite fetch --> W[Web pages]
    C -- changes --> T
    A[Admin API<br/>FastAPI] --> D
```

One process runs three things side by side: the Telegram handlers, the checker loop and,
when `ADMIN_TOKEN` is set, a small admin API.

- **Fetching** goes through the polite HTTP client from
  [py-automation-kit](https://github.com/bbubertech/py-automation-kit): it reads
  robots.txt, spaces requests to the same site, and retries 429 and 5xx answers with
  `Retry-After` respected.
- **Reading** uses selectolax and a CSS selector, or the page title without one. Prices
  are parsed in the usual local formats: `$1,299.90`, `1.299,90 TL`, `12,50 €`,
  `CHF 1'250.00`.
- **Deciding** what counts as a change: with a price on the page only the amount counts,
  so a shop changing "Price" to "Now only" is not a change. Without a price the text is
  compared.
- **Checking** happens every 30 seconds for the watches that are due, five at a time,
  each in its own database session so one broken page cannot hold up or roll back the
  others. Intervals get up to 10% jitter so watches added together drift apart.
- **Failing** politely: after five failures in a row a watch is set aside and the chat is
  told why, once. If someone blocks the bot, their watches are paused.

Everything taken from a page is HTML-escaped before it goes into a message, and links to
localhost or private networks are refused before anything is fetched.

## Admin API

| | |
| --- | --- |
| `GET /health` | No token. 503 when the database is down or the checker has not run for five minutes. |
| `GET /stats` | Chats, watches by status, changes and prices in the last 24 hours. |
| `GET /watches?status=broken` | Watches with their last error. |

Everything except `/health` needs `Authorization: Bearer $ADMIN_TOKEN`. OpenAPI docs are
at `/docs`.

## Running it

With Docker and Postgres:

```bash
cp .env.example .env     # put your BOT_TOKEN from @BotFather in it
docker compose up --build
```

Without Docker, on SQLite:

```bash
pip install -e .
alembic upgrade head
python -m pagewatch
```

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests talk to the bot through a fake Telegram session and fetch from a fake shop
through httpx's mock transport, so they need no network and no token. They cover the
add-a-watch conversation, ownership of watches between chats, price parsing, change
detection, the checker loop and the admin API. CI also runs the migrations up, checks
them against the models and back down on a real Postgres, and builds the Docker image.

## Stack

Python 3.12, aiogram 3, SQLAlchemy 2 (async) with Alembic, FastAPI, selectolax,
pydantic-settings; pytest, strict mypy and ruff.

## License

MIT
