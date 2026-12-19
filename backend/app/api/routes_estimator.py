"""Estimator endpoints (Phase 6, Architecture.md 3.4 / 3.5).

    POST /api/estimate     idea or plan text -> low / likely / high in credits,
                           per model, with the assumptions used
    GET  /api/estimate/models  the models you can pick, per provider (for the dashboard)
    GET  /api/estimates        your recent saved estimates: title + numbers, never the text

A plan file is sent as text in JSON (the dashboard reads the file in the browser), e.g.
    {"text": "<contents of Architecture.md>", "title": "SuJu plan"}

Money is returned as strings ("4629.63") so JSON floats never round it. Requests may
send numbers or strings.

Mounting (Phase 2, app/main.py):
    from app.api.routes_estimator import router as estimator_router
    app.include_router(estimator_router, dependencies=[Depends(<login required>)])
    # use the app's own session / price book instead of the ones below:
    app.dependency_overrides[routes_estimator.get_estimator_db] = deps.get_db
    app.dependency_overrides[routes_estimator.get_estimator_book] = deps.get_book
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.schemas import UtcDatetime
from app.config import get_settings
from app.cost.prices import PriceBook, load_price_book
from app.db.session import init_db, make_engine, make_session_factory
from app.estimator.estimate import DEFAULT_MODELS
from app.estimator.service import (
    MAX_TEXT_CHARS,
    EstimateResult,
    estimate_text,
)
from app.estimator.store import EstimateRecord, ensure_table

router = APIRouter(prefix="/api", tags=["estimator"])

Provider = Literal["anthropic", "openai"]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


# ---------------------------------------------------------------------------
# Dependencies (overridable by the main app, see the module docstring)
# ---------------------------------------------------------------------------


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    engine = make_engine(get_settings().db_path)
    init_db(engine)
    ensure_table(engine)
    return make_session_factory(engine)


def get_estimator_db() -> Iterator[Session]:
    """One database session per request."""
    with _session_factory()() as db:
        yield db


@lru_cache
def get_estimator_book() -> PriceBook:
    return load_price_book(get_settings().prices_file)


DbSession = Annotated[Session, Depends(get_estimator_db)]
Book = Annotated[PriceBook, Depends(get_estimator_book)]


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class EstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS, description="idea or plan text")
    title: str | None = Field(default=None, max_length=200)
    kind: Literal["idea", "plan"] | None = Field(default=None, description="default: detect")
    provider: Provider = "anthropic"
    models: list[str] | None = Field(default=None, max_length=10)
    credits_left_usd: Money | None = Field(default=None, description="default: your budget")
    save: bool = True
    store_full_text: bool = Field(default=False, description="privacy: off unless you opt in")


# ---------------------------------------------------------------------------
# Response bodies of the two read endpoints
# ---------------------------------------------------------------------------


class ModelChoice(BaseModel):
    key: str  # the id in prices.yaml, e.g. "claude-opus-5-5"
    name: str  # "Claude Opus 5.5"
    default: bool  # compared when you don't pick any models


class SavedEstimate(BaseModel):
    """One row of the `estimates` table, WITHOUT the full text (privacy, section 7)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ts: UtcDatetime
    idea_title: str
    kind: str
    provider: str
    model: str
    low_usd: float
    likely_usd: float
    high_usd: float
    has_full_text: bool  # True if you opted in to keep the text (the text isn't sent)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/estimate", response_model=EstimateResult)
def post_estimate(body: EstimateRequest, db: DbSession, book: Book) -> EstimateResult:
    try:
        return estimate_text(
            db,
            book,
            body.text,
            title=body.title,
            kind=body.kind,
            provider=body.provider,
            models=body.models,
            credits_left_usd=body.credits_left_usd,
            save=body.save,
            store_full_text=body.store_full_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/estimate/models", response_model=dict[str, list[ModelChoice]])
def get_estimate_models(book: Book) -> dict[str, list[ModelChoice]]:
    """Models in the newest price version, per provider (placeholder providers left out)."""
    out: dict[str, list[ModelChoice]] = {}
    for provider, prices in book.latest.providers.items():
        if prices.placeholder or not prices.models:
            continue
        defaults = DEFAULT_MODELS.get(provider, [])
        out[provider] = [
            ModelChoice(key=key, name=price.name, default=key in defaults)
            for key, price in prices.models.items()
        ]
    return out


@router.get("/estimates", response_model=list[SavedEstimate])
def get_recent_estimates(
    db: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 10
) -> list[SavedEstimate]:
    """Newest saved estimates first. The full text is never returned, even if it was saved."""
    ensure_table(db.get_bind())
    rows = db.scalars(
        select(EstimateRecord)
        .order_by(EstimateRecord.ts.desc(), EstimateRecord.id.desc())
        .limit(limit)
    ).all()
    return [_saved(row) for row in rows]


def _saved(row: EstimateRecord) -> SavedEstimate:
    fields = {
        name: getattr(row, name) for name in SavedEstimate.model_fields if name != "has_full_text"
    }
    return SavedEstimate(**fields, has_full_text=row.full_text is not None)
