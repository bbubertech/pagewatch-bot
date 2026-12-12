import random
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from autokit.http import PoliteClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.checker import MAX_FAILURES, CheckError, Outcome, check, extract, snapshot
from pagewatch.models import Chat, PricePoint, Watch, WatchStatus
from pagewatch.prices import Price

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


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


async def add_watch(sessions: async_sessionmaker[AsyncSession], **kw: object) -> int:
    async with sessions() as s:
        watch = Watch(url="https://shop.test/kettle", selector=".price", label="Kettle", **kw)
        s.add(Chat(id=1, watches=[watch]))
        await s.commit()
        return watch.id


async def run_check(
    sessions: async_sessionmaker[AsyncSession],
    http: PoliteClient,
    watch_id: int,
    now: datetime = NOW,
) -> tuple[Watch, Outcome]:
    async with sessions() as s:
        watch = await s.get_one(Watch, watch_id)
        outcome = await check(s, http, watch, now=now, rng=random.Random(1))
        await s.commit()
        return watch, outcome


class TestExtract:
    def test_reads_the_selected_element_with_tidy_spaces(self) -> None:
        assert extract(page("1.299,90  TL"), ".price") == "1.299,90 TL"

    def test_falls_back_to_the_title(self) -> None:
        assert extract(page("1"), "") == "Kettle | Shop"

    def test_says_when_the_selector_matches_nothing(self) -> None:
        with pytest.raises(CheckError, match=r"Nothing on the page matches '\.missing'"):
            extract(page("1"), ".missing")


class TestSnapshot:
    async def test_reads_the_price(self, http: PoliteClient, site: dict[str, Handler]) -> None:
        site["/kettle"] = html(page("$49.90"))
        snap = await snapshot(http, "https://shop.test/kettle", ".price")
        assert snap.price == Price(Decimal("49.90"), "USD")

    @pytest.mark.parametrize(
        ("status", "message"), [(404, "gone"), (403, "HTTP 403"), (500, "HTTP 500")]
    )
    async def test_explains_http_errors(
        self, http: PoliteClient, site: dict[str, Handler], status: int, message: str
    ) -> None:
        site["/kettle"] = html("nope", status)
        with pytest.raises(CheckError, match=message):
            await snapshot(http, "https://shop.test/kettle", ".price")

    async def test_respects_robots_txt(self, http: PoliteClient, site: dict[str, Handler]) -> None:
        site["/robots.txt"] = lambda _r: httpx.Response(200, text="User-agent: *\nDisallow: /")
        site["/kettle"] = html(page("$1"))
        with pytest.raises(CheckError, match=r"robots\.txt"):
            await snapshot(http, "https://shop.test/kettle", ".price")

    async def test_refuses_things_that_are_not_pages(
        self, http: PoliteClient, site: dict[str, Handler]
    ) -> None:
        site["/kettle"] = lambda _r: httpx.Response(
            200, content=b"%PDF", headers={"content-type": "application/pdf"}
        )
        with pytest.raises(CheckError, match="not a web page"):
            await snapshot(http, "https://shop.test/kettle", ".price")


class TestCheck:
    async def test_first_check_records_without_calling_it_a_change(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        site["/kettle"] = html(page("1.299,90 TL"))
        watch_id = await add_watch(sessions)

        watch, outcome = await run_check(sessions, http, watch_id)

        assert outcome.changed is False
        assert watch.last_price == Decimal("1299.90")
        assert watch.currency == "TRY"
        assert NOW + timedelta(minutes=60) <= watch.next_check_at <= NOW + timedelta(minutes=66)

    async def test_a_new_price_is_a_change_and_is_kept_in_history(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        watch_id = await add_watch(sessions)
        site["/kettle"] = html(page("1.299,90 TL"))
        await run_check(sessions, http, watch_id)
        site["/kettle"] = html(page("1.149,00 TL"))

        watch, outcome = await run_check(sessions, http, watch_id, NOW + timedelta(hours=1))

        assert outcome.changed is True
        assert outcome.before and outcome.before.price
        assert outcome.before.price.amount == Decimal("1299.90")
        assert watch.last_changed_at == NOW + timedelta(hours=1)
        async with sessions() as s:
            amounts = (await s.scalars(select(PricePoint.amount).order_by(PricePoint.at))).all()
        assert amounts == [Decimal("1299.90"), Decimal("1149.00")]

    async def test_new_wording_around_the_same_price_is_not_a_change(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        watch_id = await add_watch(sessions)
        site["/kettle"] = html(page("49,90 €"))
        await run_check(sessions, http, watch_id)
        site["/kettle"] = html(page("Now only 49,90 €"))

        _, outcome = await run_check(sessions, http, watch_id)

        assert outcome.changed is False

    async def test_text_without_a_price_is_compared_as_text(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        async with sessions() as s:
            watch = Watch(url="https://shop.test/kettle", selector=".stock", label="Stock")
            s.add(Chat(id=1, watches=[watch]))
            await s.commit()
            watch_id = watch.id
        site["/kettle"] = html(page("1"))
        await run_check(sessions, http, watch_id)
        site["/kettle"] = html(page("1").replace("In stock", "Sold out"))

        _, outcome = await run_check(sessions, http, watch_id)

        assert outcome.changed is True
        assert outcome.after and outcome.after.text == "Sold out"

    async def test_sets_a_watch_aside_after_repeated_failures(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        watch_id = await add_watch(sessions)
        site["/kettle"] = html("down", 503)

        outcomes = [(await run_check(sessions, http, watch_id))[1] for _ in range(MAX_FAILURES)]

        assert [o.broke for o in outcomes] == [False] * (MAX_FAILURES - 1) + [True]
        async with sessions() as s:
            watch = await s.get_one(Watch, watch_id)
        assert watch.status is WatchStatus.BROKEN
        assert watch.last_error == "The page answered with HTTP 503."

    async def test_a_success_clears_the_failure_count(
        self,
        sessions: async_sessionmaker[AsyncSession],
        http: PoliteClient,
        site: dict[str, Handler],
    ) -> None:
        watch_id = await add_watch(sessions)
        site["/kettle"] = html("down", 503)
        await run_check(sessions, http, watch_id)
        site["/kettle"] = html(page("$5"))

        watch, _ = await run_check(sessions, http, watch_id)

        assert (watch.failures, watch.last_error) == (0, None)
