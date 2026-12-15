"""A small admin API for whoever runs the bot: health for the orchestrator, numbers for people."""

# No "from __future__ import annotations" here: FastAPI reads the local Annotated aliases
# at runtime, which postponed annotations would turn into unresolvable strings.
import hmac
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pagewatch import __version__
from pagewatch.models import Chat, PricePoint, Watch, WatchStatus, utcnow


class CheckerState(Protocol):
    """What the API needs from the scheduler: when it last finished a pass."""

    last_run_at: datetime | None


class Health(BaseModel):
    status: str
    version: str
    database: bool
    last_check_run: datetime | None


class Stats(BaseModel):
    chats: int
    watches: dict[str, int]
    changes_last_24h: int
    prices_last_24h: int


class WatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    chat_id: int
    label: str
    url: str
    selector: str
    status: WatchStatus
    interval_minutes: int
    failures: int
    last_error: str | None
    last_checked_at: datetime | None
    next_check_at: datetime


def create_app(
    sessions: async_sessionmaker[AsyncSession],
    admin_token: str,
    scheduler: CheckerState | None = None,
) -> FastAPI:
    app = FastAPI(title="pagewatch admin", version=__version__, docs_url="/docs")

    async def session_dep() -> AsyncIterator[AsyncSession]:
        async with sessions() as s:
            yield s

    def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        given = (authorization or "").removeprefix("Bearer ")
        if not admin_token or not hmac.compare_digest(given.encode(), admin_token.encode()):
            raise HTTPException(401, "Send Authorization: Bearer <ADMIN_TOKEN>")

    Session = Annotated[AsyncSession, Depends(session_dep)]
    Admin = Depends(require_token)

    @app.get("/health", response_model=Health)
    async def health(s: Session) -> Health:
        """No token: meant for Docker and load balancer health checks."""
        try:
            await s.execute(text("select 1"))
            database = True
        except Exception:
            database = False
        last = scheduler.last_run_at if scheduler else None
        # The checker looks every 30 seconds; five minutes of silence means it is stuck.
        stale = scheduler is not None and (last is None or utcnow() - last > timedelta(minutes=5))
        body = Health(
            status="ok" if database and not stale else "degraded",
            version=__version__,
            database=database,
            last_check_run=last,
        )
        if body.status != "ok":
            raise HTTPException(503, body.model_dump(mode="json"))
        return body

    @app.get("/stats", response_model=Stats, dependencies=[Admin])
    async def stats(s: Session) -> Stats:
        since = utcnow() - timedelta(hours=24)
        rows = await s.execute(select(Watch.status, func.count()).group_by(Watch.status))
        by_status = {status: count for status, count in rows.all()}
        return Stats(
            chats=await s.scalar(select(func.count()).select_from(Chat)) or 0,
            watches={st.value: by_status.get(st, 0) for st in WatchStatus},
            changes_last_24h=await s.scalar(
                select(func.count()).select_from(Watch).where(Watch.last_changed_at >= since)
            )
            or 0,
            prices_last_24h=await s.scalar(
                select(func.count()).select_from(PricePoint).where(PricePoint.at >= since)
            )
            or 0,
        )

    @app.get("/watches", response_model=list[WatchOut], dependencies=[Admin])
    async def watches(
        s: Session,
        status: WatchStatus | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[Watch]:
        query = select(Watch).order_by(Watch.id.desc()).limit(limit)
        if status:
            query = query.where(Watch.status == status)
        return list((await s.scalars(query)).all())

    return app
