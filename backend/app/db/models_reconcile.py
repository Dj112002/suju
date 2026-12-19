"""Tables for Phase 7 (reconciliation): SuJu's numbers vs. the provider's official numbers.

    reconcile_runs   one row per "check" (one provider, a range of UTC days)
    reconcile_rows   one row per (UTC day, model) in that check, plus a day-total row

Money is stored as exact decimal TEXT (see `DecimalText`), never as float, so
"$0.10 + $0.20" stays "$0.30". Like the rest of the app, times are naive UTC.

These tables live on the same `Base` as app/db/models.py, so `init_db()` creates them
as long as this module has been imported first. `ensure_reconcile_tables(engine)`
does it explicitly (the reconcile CLI and API call it).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Engine,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db.models import Base, utcnow

# Model name used for the per-day total row of a run.
DAY_TOTAL = "(all models)"


class DecimalText(TypeDecorator):
    """Store a Python Decimal as TEXT ("12.345678") and read it back as Decimal.

    SQLite has no real decimal type (its NUMERIC is a float underneath), so text is
    the only lossless way to keep money exact.
    """

    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return str(Decimal(value))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return Decimal(value)


class ReconcileRun(Base):
    """One reconciliation check for one provider."""

    __tablename__ = "reconcile_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), index=True)  # "anthropic" / "openai"
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    # "ok" = compared; "error" = could not fetch (see `error`)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    error: Mapped[str | None] = mapped_column(Text)  # friendly message, never a key

    first_day: Mapped[date] = mapped_column(Date)  # UTC days, inclusive
    last_day: Mapped[date] = mapped_column(Date)

    # Flag a difference only when it is bigger than BOTH of these.
    threshold_pct: Mapped[Decimal] = mapped_column(DecimalText)  # 5 = 5 %
    threshold_usd: Mapped[Decimal] = mapped_column(DecimalText)

    # Anthropic says up to when its data is complete (None for OpenAI / no data yet).
    provider_data_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Totals over the COMPLETE days only (incomplete days are left out of these).
    suju_total_usd: Mapped[Decimal | None] = mapped_column(DecimalText)
    provider_total_usd: Mapped[Decimal | None] = mapped_column(DecimalText)
    flagged_count: Mapped[int] = mapped_column(Integer, default=0)
    incomplete_days: Mapped[int] = mapped_column(Integer, default=0)

    rows: Mapped[list[ReconcileRow]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="(ReconcileRow.day, ReconcileRow.model)",
    )


class ReconcileRow(Base):
    """SuJu vs. provider for one UTC day and one model (or DAY_TOTAL)."""

    __tablename__ = "reconcile_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("reconcile_runs.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[date] = mapped_column(Date)  # UTC day (providers bucket by UTC)
    model: Mapped[str] = mapped_column(String(100))

    # "match" | "mismatch" | "suju_only" | "provider_only" | "incomplete" | "no_usage"
    status: Mapped[str] = mapped_column(String(20))
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    complete: Mapped[bool] = mapped_column(Boolean, default=True)  # False = provider lagging

    suju_cost_usd: Mapped[Decimal] = mapped_column(DecimalText)
    provider_cost_usd: Mapped[Decimal | None] = mapped_column(DecimalText)  # what you're billed
    provider_list_cost_usd: Mapped[Decimal | None] = mapped_column(DecimalText)  # list price
    diff_usd: Mapped[Decimal | None] = mapped_column(DecimalText)  # SuJu - provider
    diff_pct: Mapped[Decimal | None] = mapped_column(DecimalText)  # of provider amount

    suju_tokens: Mapped[int] = mapped_column(Integer, default=0)
    provider_tokens: Mapped[int | None] = mapped_column(Integer)
    suju_messages: Mapped[int] = mapped_column(Integer, default=0)
    provider_requests: Mapped[int | None] = mapped_column(Integer)
    suju_unpriced: Mapped[int] = mapped_column(Integer, default=0)  # events with unknown cost

    explanation: Mapped[str | None] = mapped_column(Text)  # plain-words likely causes

    run: Mapped[ReconcileRun] = relationship(back_populates="rows")


def ensure_reconcile_tables(engine: Engine) -> None:
    """Create reconcile_runs / reconcile_rows if they don't exist yet."""
    Base.metadata.create_all(engine, tables=[ReconcileRun.__table__, ReconcileRow.__table__])
