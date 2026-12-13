from __future__ import annotations

import enum
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Always hands back timezone-aware UTC datetimes, also from SQLite, which drops the zone."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        return value.astimezone(UTC) if value is not None else None

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class WatchStatus(enum.StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    # Paused by the checker after repeated failures, so the user knows it was not them.
    BROKEN = "broken"


class Chat(Base):
    """A Telegram chat that uses the bot. The id is Telegram's own chat id."""

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    watches: Mapped[list[Watch]] = relationship(back_populates="chat", cascade="all, delete-orphan")


class Watch(Base):
    """One part of one page that a chat wants to hear about."""

    __tablename__ = "watches"
    __table_args__ = (
        UniqueConstraint("chat_id", "url", "selector", name="uq_watch_chat_url_selector"),
        Index("ix_watches_due", "status", "next_check_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text)
    # CSS selector for the part of the page to watch; empty means the page title.
    selector: Mapped[str] = mapped_column(String(300), default="")
    label: Mapped[str] = mapped_column(String(120))
    status: Mapped[WatchStatus] = mapped_column(
        Enum(
            WatchStatus,
            native_enum=False,
            length=16,
            values_callable=lambda e: [m.value for m in e],
        ),
        default=WatchStatus.ACTIVE,
    )
    interval_minutes: Mapped[int] = mapped_column(default=60)

    last_text: Mapped[str | None] = mapped_column(Text)
    last_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    failures: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    next_check_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    chat: Mapped[Chat] = relationship(back_populates="watches")
    prices: Mapped[list[PricePoint]] = relationship(
        back_populates="watch", cascade="all, delete-orphan", order_by="PricePoint.at"
    )


class PricePoint(Base):
    """A price seen at a check, kept so /history can show how it moved."""

    __tablename__ = "price_points"
    __table_args__ = (Index("ix_price_points_watch_at", "watch_id", "at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    watch_id: Mapped[int] = mapped_column(ForeignKey("watches.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))

    watch: Mapped[Watch] = relationship(back_populates="prices")
