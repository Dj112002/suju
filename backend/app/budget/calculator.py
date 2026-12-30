"""Budget numbers (Architecture.md section 3.3): $ left, burn rate, days left, prompts left.

Definitions (per provider):
    spent      = cost of usage since the local day of your FIRST credit entry
    $ left     = all credits (amount_usd) - spent
    burn rate  = spend in the last 1 h / 24 h / 7 d
    pace       = $ per day: last 24 h if anything was spent, else the 7-day average
    days left  = $ left / pace
    prompts left (a range) = $ left / cost of your recent prompts (last 7 days):
        low    = $ left / the more expensive prompts (75th percentile, or the average if higher)
        likely = $ left / average cost
        high   = $ left / the cheaper prompts (25th percentile, or the average if lower)

"Prompt" here means one API call (one usage row). In Claude Code one thing you type can
lead to many API calls, so the numbers are "API calls left", which is what you pay for.
Unpriced usage (model missing from prices.yaml) can't be counted and is reported apart.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.budget.mood import MoodInputs, MoodResult, MoodRules, QuietHours, compute_mood
from app.db.models import Credit, UsageEvent, utcnow
from app.reports import day_bounds_utc, local_timezone

# How far back "your recent prompts" goes, and at most how many we look at.
RECENT_WINDOW = timedelta(days=7)
RECENT_LIMIT = 500
TOP_MODELS = 5


@dataclass
class BurnRate:
    last_1h_usd: float = 0.0
    last_24h_usd: float = 0.0
    last_7d_usd: float = 0.0
    per_day_usd: float | None = None  # the pace used for "days left"
    basis: str | None = None  # "24h" or "7d" (which window the pace came from)


@dataclass
class PromptsLeft:
    low: int
    likely: int
    high: int
    average_cost_usd: float
    sample_size: int  # how many recent prompts the range is based on


@dataclass
class ModelPromptsLeft:
    model: str
    messages: int  # recent prompts with this model
    average_cost_usd: float
    prompts_left: int | None  # at this model's average (None if no credits)


@dataclass
class ProviderBudget:
    provider: str
    credits_usd: float = 0.0  # what you typed (counts for $ left)
    first_credit_on: date | None = None
    spent_usd: float = 0.0  # since first_credit_on
    unpriced_messages: int = 0  # since first_credit_on, not in spent_usd
    usd_left: float | None = None  # None = no credits entered
    fraction_left: float | None = None
    burn: BurnRate = field(default_factory=BurnRate)
    days_left: float | None = None
    prompts_left: PromptsLeft | None = None
    by_model: list[ModelPromptsLeft] = field(default_factory=list)


@dataclass
class BudgetSnapshot:
    computed_at: datetime  # naive UTC
    providers: list[ProviderBudget]
    usd_left_total: float | None
    mood: MoodResult


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def percentile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolated percentile of an already sorted, non-empty list (q in 0..1)."""
    pos = q * (len(sorted_values) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def prompts_left_range(usd_left: float, costs: list[float]) -> PromptsLeft | None:
    """The low / likely / high number of prompts `usd_left` pays for (None if no history)."""
    costs = sorted(c for c in costs if c > 0)
    if not costs:
        return None
    avg = sum(costs) / len(costs)
    left = max(usd_left, 0.0)
    expensive = max(percentile(costs, 0.75), avg)
    cheap = min(percentile(costs, 0.25), avg)
    return PromptsLeft(
        low=math.floor(left / expensive),
        likely=math.floor(left / avg),
        high=math.floor(left / cheap),
        average_cost_usd=avg,
        sample_size=len(costs),
    )


def burn_rate(db: Session, provider: str | None, now: datetime) -> BurnRate:
    """Spend over the last 1 h / 24 h / 7 d, and the daily pace."""
    b = BurnRate(
        last_1h_usd=_spent(db, provider, now - timedelta(hours=1), now),
        last_24h_usd=_spent(db, provider, now - timedelta(hours=24), now),
        last_7d_usd=_spent(db, provider, now - timedelta(days=7), now),
    )
    if b.last_24h_usd > 0:
        b.per_day_usd, b.basis = b.last_24h_usd, "24h"
    elif b.last_7d_usd > 0:
        b.per_day_usd, b.basis = b.last_7d_usd / 7, "7d"
    return b


def _spent(db: Session, provider: str | None, start: datetime, end: datetime | None) -> float:
    query = select(func.coalesce(func.sum(UsageEvent.cost_usd), 0.0)).where(
        UsageEvent.ts >= start, UsageEvent.cost_usd.is_not(None)
    )
    if end is not None:
        query = query.where(UsageEvent.ts <= end)
    if provider:
        query = query.where(UsageEvent.provider == provider)
    return float(db.scalar(query) or 0.0)


def _recent_costs(db: Session, provider: str, now: datetime) -> list[tuple[str, float]]:
    """(model, cost) of up to RECENT_LIMIT recent priced prompts, newest first."""
    rows = db.execute(
        select(UsageEvent.model, UsageEvent.cost_usd)
        .where(
            UsageEvent.provider == provider,
            UsageEvent.ts >= now - RECENT_WINDOW,
            UsageEvent.cost_usd.is_not(None),
        )
        .order_by(UsageEvent.id.desc())
        .limit(RECENT_LIMIT)
    ).all()
    return [(model, float(cost)) for model, cost in rows]


# ---------------------------------------------------------------------------
# Per provider and overall
# ---------------------------------------------------------------------------


def known_providers(db: Session) -> list[str]:
    """Providers that have credits or usage (Anthropic is always shown)."""
    found = set(db.scalars(select(Credit.provider).distinct()))
    found |= set(db.scalars(select(UsageEvent.provider).distinct()))
    found.add("anthropic")
    return sorted(found)


def provider_budget(
    db: Session, provider: str, now: datetime | None = None, tz: tzinfo | None = None
) -> ProviderBudget:
    now = now or utcnow()
    tz = tz or local_timezone()
    pb = ProviderBudget(provider=provider)

    credits = db.scalars(select(Credit).where(Credit.provider == provider)).all()
    for c in credits:
        pb.credits_usd += c.amount_usd
    pb.burn = burn_rate(db, provider, now)
    recent = _recent_costs(db, provider, now)

    if credits:
        pb.first_credit_on = min(c.added_on for c in credits)
        since, _ = day_bounds_utc(pb.first_credit_on, tz)
        pb.spent_usd = _spent(db, provider, since, None)
        pb.unpriced_messages = (
            db.scalar(
                select(func.count()).where(
                    UsageEvent.provider == provider,
                    UsageEvent.ts >= since,
                    UsageEvent.cost_usd.is_(None),
                )
            )
            or 0
        )
        pb.usd_left = pb.credits_usd - pb.spent_usd
        pb.fraction_left = pb.usd_left / pb.credits_usd if pb.credits_usd > 0 else 0.0
        if pb.usd_left <= 0:
            pb.days_left = 0.0
        elif pb.burn.per_day_usd:
            pb.days_left = pb.usd_left / pb.burn.per_day_usd
        pb.prompts_left = prompts_left_range(pb.usd_left, [cost for _, cost in recent])

    # Per model: average recent cost, and how many more of those $ left pays for.
    per_model: dict[str, list[float]] = defaultdict(list)
    for model, cost in recent:
        per_model[model].append(cost)
    for model, costs in sorted(per_model.items(), key=lambda kv: -len(kv[1]))[:TOP_MODELS]:
        avg = sum(costs) / len(costs)
        left = None
        if pb.usd_left is not None and avg > 0:
            left = math.floor(max(pb.usd_left, 0.0) / avg)
        pb.by_model.append(ModelPromptsLeft(model, len(costs), avg, left))
    return pb


def mood_inputs(
    db: Session,
    providers: list[ProviderBudget],
    now: datetime,
    tz: tzinfo,
    quiet_hours: QuietHours | None,
    user_active_at: datetime | None = None,
) -> MoodInputs:
    fractions = [p.fraction_left for p in providers if p.fraction_left is not None]
    days = [p.days_left for p in providers if p.fraction_left is not None]
    days = [d for d in days if d is not None]

    newest = db.scalar(select(UsageEvent).order_by(UsageEvent.id.desc()).limit(1))
    average = None
    if newest is not None:
        avg_query = select(func.avg(UsageEvent.cost_usd)).where(
            UsageEvent.provider == newest.provider,
            UsageEvent.id != newest.id,
            UsageEvent.ts >= now - RECENT_WINDOW,
            UsageEvent.cost_usd.is_not(None),
        )
        average = db.scalar(avg_query)

    local_now = now.replace(tzinfo=UTC).astimezone(tz)
    return MoodInputs(
        now=now,
        fraction_left=min(fractions, default=None),
        days_left=min(days, default=None),
        last_activity=_newest(db.scalar(select(func.max(UsageEvent.ts))), user_active_at),
        newest_seen_at=newest.created_at if newest is not None else None,
        newest_cost_usd=newest.cost_usd if newest is not None else None,
        average_cost_usd=float(average) if average is not None else None,
        in_quiet_hours=bool(quiet_hours and quiet_hours.contains(local_now.time())),
    )


def _newest(*times: datetime | None) -> datetime | None:
    known = [t for t in times if t is not None]
    return max(known) if known else None


def budget_snapshot(
    db: Session,
    rules: MoodRules,
    quiet_hours: QuietHours | None = None,
    now: datetime | None = None,
    tz: tzinfo | None = None,
    user_active_at: datetime | None = None,
) -> BudgetSnapshot:
    """Everything the budget page, the summary and the pet need, in one go."""
    now = now or utcnow()
    tz = tz or local_timezone()
    providers = [provider_budget(db, p, now, tz) for p in known_providers(db)]
    lefts = [p.usd_left for p in providers if p.usd_left is not None]
    mood = compute_mood(mood_inputs(db, providers, now, tz, quiet_hours, user_active_at), rules)
    return BudgetSnapshot(
        computed_at=now,
        providers=providers,
        usd_left_total=sum(lefts) if lefts else None,
        mood=mood,
    )


def daily_spend(
    db: Session, days: int, now: datetime | None = None, tz: tzinfo | None = None
) -> list[tuple[date, float]]:
    """[(local date, $ spent)] for the last `days` local days, oldest first (for the chart)."""
    now = now or utcnow()
    tz = tz or local_timezone()
    today = now.replace(tzinfo=UTC).astimezone(tz).date()
    first = today - timedelta(days=days - 1)
    start, _ = day_bounds_utc(first, tz)
    totals = {first + timedelta(days=i): 0.0 for i in range(days)}
    rows = db.execute(
        select(UsageEvent.ts, UsageEvent.cost_usd).where(
            UsageEvent.ts >= start, UsageEvent.cost_usd.is_not(None)
        )
    )
    for ts, cost in rows:
        day = ts.replace(tzinfo=UTC).astimezone(tz).date()
        if day in totals:
            totals[day] += cost
    return list(totals.items())
