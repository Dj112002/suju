"""Read-only database helpers for the estimator.

profile_from_history(db, book, provider)  -> CallProfile   your average API call
credits_left(db, provider)                -> Decimal|None  simple "$ left"

Only numbers are read (token counts, costs, session ids); there is no text to read.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cost.engine import compute_cost
from app.cost.prices import PriceBook
from app.cost.service import price_for_stored_event, usage_of
from app.db.models import Credit, UsageEvent
from app.estimator.estimate import (
    CALLS_PER_SIZE,
    DEFAULT_PROFILE,
    PICO,
    CallProfile,
    CostByKind,
    to_decimal,
)

HISTORY_DAYS = 90  # only recent habits count
MAX_EVENTS = 20_000  # newest calls used for the averages (keeps it fast)
MIN_CALLS = 50  # fewer priced calls than this -> use the default profile
SESSION_MIN_CALLS = 20  # a "real" work session has at least this many calls
MIN_SESSIONS = 8  # need this many real sessions to rescale calls per unit
SCALE_LIMITS = (Decimal("0.5"), Decimal("3"))


def profile_from_history(
    db: Session, book: PriceBook, provider: str = "anthropic", now: datetime | None = None
) -> CallProfile:
    """Average tokens and $ of one API call over the last 90 days (or the default)."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    since = now - timedelta(days=HISTORY_DAYS)
    events = db.scalars(
        select(UsageEvent)
        .where(
            UsageEvent.provider == provider,
            UsageEvent.cost_status == "ok",
            UsageEvent.ts >= since,
        )
        .order_by(UsageEvent.ts.desc())
        .limit(MAX_EVENTS)
    ).all()
    if len(events) < MIN_CALLS:
        return DEFAULT_PROFILE.model_copy(
            update={
                "calls_seen": len(events),
                "calls_scale_note": (
                    f"Only {len(events)} priced calls in the last {HISTORY_DAYS} days "
                    f"(need {MIN_CALLS}), so default token numbers are used."
                ),
            }
        )

    n = len(events)
    # Your real $ per call, split by kind, using the price each event was billed with.
    total = CostByKind()
    for e in events:
        found = price_for_stored_event(e, book)
        if found is not None:
            total = total.plus(CostByKind.from_breakdown(compute_cost(usage_of(e), found)))
    per_call = total.scaled(Decimal(1) / n).rounded_to(PICO)

    by_model = Counter(e.model for e in events)
    mix = [f"{m} ({c * 100 // n}%)" for m, c in by_model.most_common(4)]

    # Calls per session -> optional rescale of CALLS_PER_SIZE (a session ~ a medium unit).
    per_session = Counter(e.session_id for e in events if e.session_id)
    real_sessions = [c for c in per_session.values() if c >= SESSION_MIN_CALLS]
    scale = Decimal(1)
    note = (
        f"Calls per unit are the defaults: {len(real_sessions)} Claude Code sessions with "
        f"{SESSION_MIN_CALLS}+ calls found, {MIN_SESSIONS} needed to calibrate them."
    )
    if len(real_sessions) >= MIN_SESSIONS:
        median = Decimal(str(statistics.median(real_sessions)))
        medium_likely = Decimal(CALLS_PER_SIZE["M"][1])
        lo, hi = SCALE_LIMITS
        scale = max(lo, min(hi, (median / medium_likely).quantize(Decimal("0.01"))))
        note = (
            f"your median Claude Code session has {median} calls, and one session is "
            f"treated as one medium unit ({medium_likely} calls); limited to {lo}-{hi}."
        )

    def mean(attr: str) -> int:
        return round(sum(getattr(e, attr) for e in events) / n)

    return CallProfile(
        input_tokens=mean("input_tokens"),
        output_tokens=mean("output_tokens"),
        cache_write_5m=mean("cache_write_5m"),
        cache_write_1h=mean("cache_write_1h"),
        cache_read=mean("cache_read"),
        source="history",
        calls_seen=n,
        sessions_seen=len(per_session),
        since=min(e.ts for e in events).date(),
        mix_cost_per_call=per_call,
        mix_models=mix,
        mix_top_model=by_model.most_common(1)[0][0],
        calls_scale=scale,
        calls_scale_note=note,
    )


def credits_left(db: Session, provider: str = "anthropic") -> Decimal | None:
    """Money left for a provider: credits you added minus measured spend since the first.

    Uses the budget module (Phase 2) so the number matches the dashboard. If that module
    isn't available, the same simple sum is done here. None if no credits were entered.
    """
    try:
        from app.budget.calculator import provider_budget
    except ImportError:  # pragma: no cover - budget module missing
        provider_budget = None
    if provider_budget is not None:
        left = provider_budget(db, provider).usd_left
        return None if left is None else to_decimal(left).quantize(Decimal("0.01"))

    total, first_day = db.execute(
        select(func.sum(Credit.amount_usd), func.min(Credit.added_on)).where(
            Credit.provider == provider
        )
    ).one()
    if total is None or first_day is None:
        return None
    start = _local_midnight_utc(first_day)
    spent = db.scalar(
        select(func.sum(UsageEvent.cost_usd)).where(
            UsageEvent.provider == provider, UsageEvent.ts >= start
        )
    )
    return (to_decimal(total) - to_decimal(spent or 0)).quantize(Decimal("0.01"))


def _local_midnight_utc(day: date) -> datetime:
    local = datetime.combine(day, time.min).astimezone()  # your computer's time zone
    return local.astimezone(UTC).replace(tzinfo=None)
