"""Read-only numbers for the dashboard and the pet (Architecture.md section 3.5).

GET /api/health     is the backend running? (no login needed; no data)
GET /api/summary    $ left, today, 7 days, burn rate, mood, per provider, 14-day chart
                    (login cookie, or the desktop pet's device token: read-only)
GET /api/budget     the budget page: per provider credits / spent / left / pace / prompts left
GET /api/events     per-prompt table (paginated, newest first, numbers only)
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import Book, DbSession, PresetsDep, Rules
from app.api.pet_settings import Presets, load_pet_settings
from app.api.schemas import (
    BudgetOut,
    BurnRateOut,
    DailySpendOut,
    DaySummaryOut,
    EventsPageOut,
    MoodOut,
    ProviderBudgetOut,
    SummaryOut,
    UsageEventOut,
)
from app.auth.deps import require_api_user, require_pet, require_reader
from app.budget.calculator import BudgetSnapshot, budget_snapshot, burn_rate, daily_spend
from app.budget.mood import MoodRules
from app.db.models import UsageEvent
from app.reports import spent_on_day

CHART_DAYS = 14

public_router = APIRouter(prefix="/api", tags=["summary"])
# Every route on this router needs a logged-in user (dependencies=... runs for each one).
router = APIRouter(prefix="/api", tags=["summary"], dependencies=[Depends(require_api_user)])
# Read-only routes the desktop pet also reads with its token (app/auth/pet_token.py).
reader_router = APIRouter(prefix="/api", tags=["summary"], dependencies=[Depends(require_reader)])
# The one thing the pet may write: "the user is at the keyboard now" (no data, just a time).
pet_router = APIRouter(prefix="/api", tags=["summary"], dependencies=[Depends(require_pet)])


@public_router.get("/health")
def health() -> dict[str, bool]:
    """Lets the pet / scripts check that the backend is up. Returns no data."""
    return {"ok": True}


def current_snapshot(
    db: Session, rules: MoodRules, presets: Presets, user_active_at: datetime | None = None
) -> BudgetSnapshot:
    """Budget + mood right now (quiet hours come from the saved pet settings)."""
    quiet = load_pet_settings(db, presets).quiet_hours
    return budget_snapshot(db, rules, quiet_hours=quiet, user_active_at=user_active_at)


def user_active_at(request: Request) -> datetime | None:
    """When the pet last said the user was at the keyboard (naive UTC; None = never)."""
    return getattr(request.app.state, "user_active_at", None)


@pet_router.post("/pet/activity", status_code=204)
def pet_activity(request: Request) -> None:
    """The pet calls this at most once a minute while you use the keyboard or mouse, so the
    dashboard's mood counts typing as activity, like the pet does. Only a time is kept, in
    memory."""
    request.app.state.user_active_at = datetime.now(UTC).replace(tzinfo=None)


@reader_router.get("/summary", response_model=SummaryOut)
def summary(
    request: Request,
    db: DbSession,
    book: Book,
    rules: Rules,
    presets: PresetsDep,
    day: Annotated[date | None, Query(description="another local day for 'today'")] = None,
) -> SummaryOut:
    snap = current_snapshot(db, rules, presets, user_active_at(request))
    now = snap.computed_at
    return SummaryOut(
        generated_at=now,
        mood=MoodOut.model_validate(snap.mood),
        usd_left_total=snap.usd_left_total,
        providers=[ProviderBudgetOut.model_validate(p) for p in snap.providers],
        burn=BurnRateOut.model_validate(burn_rate(db, None, now)),
        today=DaySummaryOut.model_validate(spent_on_day(db, book, day=day)),
        spent_7d_usd=sum(cost for _, cost in daily_spend(db, 7, now)),
        daily=[DailySpendOut(day=d, cost_usd=c) for d, c in daily_spend(db, CHART_DAYS, now)],
    )


@router.get("/budget", response_model=BudgetOut)
def budget(request: Request, db: DbSession, rules: Rules, presets: PresetsDep) -> BudgetOut:
    snap = current_snapshot(db, rules, presets, user_active_at(request))
    return BudgetOut(
        computed_at=snap.computed_at,
        usd_left_total=snap.usd_left_total,
        providers=[ProviderBudgetOut.model_validate(p) for p in snap.providers],
        mood=MoodOut.model_validate(snap.mood),
    )


@router.get("/events", response_model=EventsPageOut)
def events(
    db: DbSession,
    since: Annotated[datetime | None, Query(description="events at/after this time")] = None,
    until: Annotated[datetime | None, Query(description="events before this time")] = None,
    provider: str | None = None,
    model: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 50,
) -> EventsPageOut:
    """Usage events, newest first. Times without a timezone are taken as UTC."""
    filters = []
    if since is not None:
        filters.append(UsageEvent.ts >= _naive_utc(since))
    if until is not None:
        filters.append(UsageEvent.ts < _naive_utc(until))
    if provider:
        filters.append(UsageEvent.provider == provider)
    if model:
        filters.append(UsageEvent.model == model)

    total = db.scalar(select(func.count()).select_from(UsageEvent).where(*filters)) or 0
    rows = db.scalars(
        select(UsageEvent)
        .where(*filters)
        .order_by(UsageEvent.ts.desc(), UsageEvent.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return EventsPageOut(
        items=[UsageEventOut.model_validate(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
    )


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value
