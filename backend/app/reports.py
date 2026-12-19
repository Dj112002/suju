"""Spend summaries built from usage_events ("spent today").

`spent_on_day()` returns plain dataclasses, so the CLI prints them now and the
FastAPI `/api/summary` endpoint (Phase 2) can return the same data as JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cost.engine import cache_savings, compute_cost
from app.cost.prices import PriceBook
from app.cost.service import price_for_stored_event, usage_of
from app.db.models import UsageEvent

TOKEN_KINDS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")


@dataclass
class TokenTotals:
    input: int = 0
    output: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    thinking: int = 0  # already included in output; shown for information

    def add(self, e: UsageEvent) -> None:
        self.input += e.input_tokens
        self.output += e.output_tokens
        self.cache_write_5m += e.cache_write_5m
        self.cache_write_1h += e.cache_write_1h
        self.cache_read += e.cache_read
        self.thinking += e.thinking_tokens

    @property
    def total(self) -> int:
        return (
            self.input + self.output + self.cache_write_5m + self.cache_write_1h + self.cache_read
        )


@dataclass
class ModelSpend:
    model: str
    messages: int = 0
    cost_usd: float = 0.0
    unpriced_messages: int = 0  # unknown model -> cost not included in cost_usd
    tokens: TokenTotals = field(default_factory=TokenTotals)


@dataclass
class DaySummary:
    day: date
    timezone_name: str
    by_model: list[ModelSpend]
    tokens: TokenTotals
    cost_by_kind: dict[str, float]  # input/output/cache_.../web_search -> USD
    total_cost_usd: float
    messages: int
    cache_read_savings: float  # saved because cache reads are cheap
    cache_write_premium: float  # extra paid for writing the cache
    unpriced_messages: int
    unpriced_models: list[str]

    @property
    def cache_net_savings(self) -> float:
        return self.cache_read_savings - self.cache_write_premium


def day_bounds_utc(day: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Start/end of a LOCAL calendar day, as naive UTC datetimes (how ts is stored)."""
    start_local = datetime.combine(day, time.min, tzinfo=tz)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return _to_naive_utc(start_local), _to_naive_utc(end_local)


def _to_naive_utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(tzinfo=None)


def local_timezone() -> tzinfo:
    return datetime.now().astimezone().tzinfo or UTC


def spent_on_day(
    db: Session, book: PriceBook, day: date | None = None, tz: tzinfo | None = None
) -> DaySummary:
    """Everything spent on one local calendar day (default: today)."""
    tz = tz or local_timezone()
    day = day or datetime.now(tz).date()
    start, end = day_bounds_utc(day, tz)
    events = db.scalars(select(UsageEvent).where(UsageEvent.ts >= start, UsageEvent.ts < end)).all()

    models: dict[str, ModelSpend] = {}
    tokens = TokenTotals()
    cost_by_kind = {k: 0.0 for k in (*TOKEN_KINDS, "web_search")}
    read_savings = write_premium = 0.0
    unpriced_models: set[str] = set()

    for e in events:
        spend = models.setdefault(e.model, ModelSpend(model=e.model))
        spend.messages += 1
        spend.tokens.add(e)
        tokens.add(e)
        if e.cost_usd is None:
            spend.unpriced_messages += 1
            unpriced_models.add(e.model)
            continue
        spend.cost_usd += e.cost_usd

        # Split by token kind, using the same price version the event was billed with.
        found = price_for_stored_event(e, book)
        if found is None:
            continue
        breakdown = compute_cost(usage_of(e), found)
        for kind in cost_by_kind:
            cost_by_kind[kind] += getattr(breakdown, kind)
        savings = cache_savings(usage_of(e), found)
        read_savings += savings.read_savings
        write_premium += savings.write_premium

    by_model = sorted(models.values(), key=lambda m: m.cost_usd, reverse=True)
    return DaySummary(
        day=day,
        timezone_name=datetime.combine(day, time(12), tzinfo=tz).tzname() or str(tz),
        by_model=by_model,
        tokens=tokens,
        cost_by_kind=cost_by_kind,
        total_cost_usd=sum(m.cost_usd for m in by_model),
        messages=len(events),
        cache_read_savings=read_savings,
        cache_write_premium=write_premium,
        unpriced_messages=sum(m.unpriced_messages for m in by_model),
        unpriced_models=sorted(unpriced_models),
    )
