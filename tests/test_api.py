from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.api import create_app
from pagewatch.models import Chat, PricePoint, Watch, WatchStatus, utcnow

TOKEN = "admin-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeScheduler:
    last_run_at: datetime | None = None


@pytest.fixture
def scheduler() -> FakeScheduler:
    s = FakeScheduler()
    s.last_run_at = utcnow()
    return s


@pytest.fixture
async def api(
    sessions: async_sessionmaker[AsyncSession], scheduler: FakeScheduler
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(sessions, TOKEN, scheduler)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://admin.test") as client:
        yield client


async def seed(sessions: async_sessionmaker[AsyncSession]) -> None:
    now = utcnow()
    async with sessions() as s:
        s.add(Chat(id=1))
        s.add(Chat(id=2))
        ok = Watch(chat_id=1, url="https://a.test", label="A", last_changed_at=now)
        broken = Watch(
            chat_id=2,
            url="https://b.test",
            label="B",
            status=WatchStatus.BROKEN,
            failures=5,
            last_error="The page is gone (404).",
            last_changed_at=now - timedelta(days=3),
        )
        s.add_all(
            [
                ok,
                broken,
                Watch(chat_id=1, url="https://c.test", label="C", status=WatchStatus.PAUSED),
            ]
        )
        await s.flush()
        s.add(PricePoint(watch_id=ok.id, amount=Decimal("10"), at=now))
        s.add(PricePoint(watch_id=ok.id, amount=Decimal("11"), at=now - timedelta(days=2)))
        await s.commit()


async def test_health_needs_no_token(api: httpx.AsyncClient) -> None:
    res = await api.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


async def test_health_reports_a_stuck_checker(
    api: httpx.AsyncClient, scheduler: FakeScheduler
) -> None:
    scheduler.last_run_at = datetime.now(UTC) - timedelta(minutes=10)
    res = await api.get("/health")
    assert res.status_code == 503
    assert res.json()["detail"]["status"] == "degraded"


async def test_everything_else_needs_the_token(api: httpx.AsyncClient) -> None:
    assert (await api.get("/stats")).status_code == 401
    assert (await api.get("/stats", headers={"Authorization": "Bearer nope"})).status_code == 401


async def test_stats(api: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]) -> None:
    await seed(sessions)
    res = await api.get("/stats", headers=AUTH)
    assert res.json() == {
        "chats": 2,
        "watches": {"active": 1, "paused": 1, "broken": 1},
        "changes_last_24h": 1,
        "prices_last_24h": 1,
    }


async def test_lists_broken_watches_with_their_errors(
    api: httpx.AsyncClient, sessions: async_sessionmaker[AsyncSession]
) -> None:
    await seed(sessions)
    res = await api.get("/watches", params={"status": "broken"}, headers=AUTH)
    [row] = res.json()
    assert (row["label"], row["failures"], row["last_error"]) == ("B", 5, "The page is gone (404).")
