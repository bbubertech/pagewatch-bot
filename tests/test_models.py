import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch.models import Base, Chat, PricePoint, Watch, WatchStatus


async def test_deleting_a_chat_removes_its_watches_and_prices(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as s:
        watch = Watch(url="https://shop.test/p/1", selector=".price", label="Kettle")
        watch.prices.append(PricePoint(amount=Decimal("49.90")))
        s.add(Chat(id=42, username="selin", watches=[watch]))
        await s.commit()

        await s.delete(await s.get_one(Chat, 42))
        await s.commit()

        assert await s.scalar(select(func.count()).select_from(Watch)) == 0
        assert await s.scalar(select(func.count()).select_from(PricePoint)) == 0


async def test_new_watches_start_active_and_due(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as s:
        s.add(Chat(id=1, watches=[Watch(url="https://a.test", label="A")]))
        await s.commit()
        watch = await s.scalar(select(Watch))

    assert watch is not None
    assert watch.status is WatchStatus.ACTIVE
    assert watch.failures == 0
    assert watch.selector == ""


def test_migrations_build_the_same_schema_as_the_models(tmp_path: Path) -> None:
    db = tmp_path / "migrated.db"
    subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"url=sqlite+aiosqlite:///{db}", "upgrade", "head"],
        check=True,
        cwd=Path(__file__).parent.parent,
        capture_output=True,
    )

    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    engine = create_engine(f"sqlite:///{db}")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []
