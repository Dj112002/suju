"""Database tables (Architecture.md section 6), written with SQLAlchemy 2.x.

Privacy rule (section 7): no table has a column for prompt or response text.
We only keep numbers, model names, ids, timestamps and the project folder name.

Phase 1 uses: usage_events, prices, ingest_files.
Created now but used from Phase 2: credits.
Times are stored as UTC without a timezone (SQLite has no timezone type).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """Current time in UTC, without tzinfo (how we store all times)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class UsageEvent(Base):
    """One billed API response (for Claude Code: one assistant message)."""

    __tablename__ = "usage_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20))  # "claude_code" now; "proxy" in Phase 5
    provider: Mapped[str] = mapped_column(String(20))  # "anthropic" / "openai"
    model: Mapped[str] = mapped_column(String(100), index=True)
    # The API message id, e.g. "msg_01...". Unique: this is how we deduplicate.
    message_id: Mapped[str] = mapped_column(String(100), unique=True)
    session_id: Mapped[str | None] = mapped_column(String(100), index=True)
    project: Mapped[str | None] = mapped_column(String(255))  # Claude Code project folder name
    is_subagent: Mapped[bool] = mapped_column(Boolean, default=False)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)  # UTC

    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)  # includes thinking
    thinking_tokens: Mapped[int] = mapped_column(Integer, default=0)  # part of output, for info
    cache_write_5m: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_1h: Mapped[int] = mapped_column(Integer, default=0)
    cache_read: Mapped[int] = mapped_column(Integer, default=0)
    web_search_requests: Mapped[int] = mapped_column(Integer, default=0)
    speed: Mapped[str | None] = mapped_column(String(20))  # "standard" / "fast"
    inference_geo: Mapped[str | None] = mapped_column(String(20))  # "global" / "us" / ...

    # Cost. NULL when we could not price it (see cost_status) - never a fake $0.
    cost_usd: Mapped[float | None] = mapped_column(Float)
    price_version: Mapped[str | None] = mapped_column(String(50))
    # "ok" | "unknown_model" | "pricing_error"
    cost_status: Mapped[str] = mapped_column(String(20), default="ok", index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Price(Base):
    """Snapshot of prices.yaml, so every price_version in usage_events is explainable."""

    __tablename__ = "prices"
    __table_args__ = (UniqueConstraint("provider", "model", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(50))
    effective_from: Mapped[date] = mapped_column(Date)
    price_in: Mapped[float] = mapped_column(Float)  # USD per 1M tokens
    price_out: Mapped[float] = mapped_column(Float)
    price_cache_write_5m: Mapped[float] = mapped_column(Float)
    price_cache_write_1h: Mapped[float] = mapped_column(Float)
    price_cache_read: Mapped[float] = mapped_column(Float)
    extra: Mapped[dict | None] = mapped_column(JSON)  # fast / long_context / geo multiplier
    source_url: Mapped[str | None] = mapped_column(String(255))
    checked_on: Mapped[date | None] = mapped_column(Date)


class Credit(Base):
    """Money you added on a provider's billing page (section 3.3)."""

    __tablename__ = "credits"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    amount_usd: Mapped[float] = mapped_column(Float)  # credits you typed
    paid_total_usd: Mapped[float | None] = mapped_column(Float)  # optional: amount paid (info only)
    added_on: Mapped[date] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class IngestFile(Base):
    """How far we have read each Claude Code .jsonl file, so re-runs don't re-read it."""

    __tablename__ = "ingest_files"

    path: Mapped[str] = mapped_column(String(1024), primary_key=True)
    inode: Mapped[int | None] = mapped_column(Integer)  # detects a replaced file
    offset: Mapped[int] = mapped_column(Integer, default=0)  # bytes already processed
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
