from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from autokit.http import PoliteClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.db import make_engine, make_sessionmaker
from pagewatch.models import Base


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A fresh in-memory database per test."""
    engine = make_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield make_sessionmaker(engine)
    await engine.dispose()


def page(price: str, title: str = "Kettle | Shop") -> str:
    return f"""<html><head><title>{title}</title></head><body>
      <h1>Kettle</h1><p class="price"> {price} </p><span class="stock">In stock</span>
    </body></html>"""


Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def site() -> dict[str, Handler]:
    """Routes for a fake shop. robots.txt is missing, so everything is allowed."""
    return {}


@pytest.fixture
async def http(site: dict[str, Handler]) -> AsyncIterator[PoliteClient]:
    def handle(request: httpx.Request) -> httpx.Response:
        route = site.get(request.url.path)
        return route(request) if route else httpx.Response(404)

    async def no_sleep(_: float) -> None:
        return None

    client = PoliteClient(
        user_agent="pagewatch-test",
        transport=httpx.MockTransport(handle),
        sleep=no_sleep,
        max_retries=1,
    )
    yield client
    await client.aclose()


def html(body: str, status: int = 200) -> Handler:
    return lambda _request: httpx.Response(status, text=body, headers={"content-type": "text/html"})
