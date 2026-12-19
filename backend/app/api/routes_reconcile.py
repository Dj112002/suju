"""Reconciliation endpoints (Phase 7) for the dashboard.

    GET  /api/reconcile/latest?provider=all     last saved check per provider + "is a key set?"
    POST /api/reconcile/run                     run a check now, body: {"provider": "anthropic",
                                                "days": 7, "threshold_pct": "5",
                                                "threshold_usd": "0.05"} (all optional)

Money is returned as strings ("1.234500") so JSON floats never round it.

Mounting (Phase 2, app/main.py):
    from app.api.routes_reconcile import router as reconcile_router
    app.include_router(reconcile_router, dependencies=[Depends(<login required>)])

The database session comes from `get_reconcile_db` below: it uses the main app's
`app.state.session_factory` (set up in app/main.py) when there is one, and otherwise
opens the database from the settings itself. Either way it makes sure the
reconcile tables exist. Tests can swap it with `app.dependency_overrides`.

Keys can't be set through the API on purpose: they are typed into
`python -m app.reconcile set-key <provider>` so they never travel over HTTP.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models_reconcile import ensure_reconcile_tables
from app.db.session import init_db, make_engine, make_session_factory
from app.reconcile import keys
from app.reconcile.service import (
    DEFAULT_THRESHOLD_PCT,
    DEFAULT_THRESHOLD_USD,
    Thresholds,
    latest_run,
    run_reconcile,
    run_to_dict,
)

router = APIRouter(prefix="/api/reconcile", tags=["reconcile"])

ProviderChoice = Literal["anthropic", "openai", "all"]


@lru_cache
def _own_session_factory() -> sessionmaker[Session]:
    """Used only when the main app didn't provide app.state.session_factory."""
    engine = make_engine(get_settings().db_path)
    init_db(engine)
    return make_session_factory(engine)


_engines_ready: set[int] = set()  # engines we've already created our tables on


def get_reconcile_db(request: Request) -> Iterator[Session]:
    """One database session per request (like Flask-SQLAlchemy's db.session)."""
    factory = getattr(request.app.state, "session_factory", None) or _own_session_factory()
    engine = factory.kw.get("bind")
    if engine is not None and id(engine) not in _engines_ready:
        ensure_reconcile_tables(engine)
        _engines_ready.add(id(engine))
    with factory() as db:
        yield db


# "Give me a DB session" as a reusable type (FastAPI's Annotated style).
DbSession = Annotated[Session, Depends(get_reconcile_db)]


def _providers(choice: str) -> list[str]:
    return list(keys.PROVIDERS) if choice == "all" else [choice]


@router.get("/latest")
def get_latest(db: DbSession, provider: Annotated[ProviderChoice, Query()] = "all") -> dict:
    """The newest saved check for each provider (None if never run)."""
    out = {}
    for p in _providers(provider):
        run = latest_run(db, p)
        out[p] = {
            "key_configured": keys.has_admin_key(p),
            "key_help": keys.KEY_HELP[p],
            "run": run_to_dict(run) if run else None,
        }
    return {"providers": out}


class RunRequest(BaseModel):
    provider: ProviderChoice = "all"
    days: int = Field(default=7, ge=1, le=365)
    threshold_pct: str = str(DEFAULT_THRESHOLD_PCT)
    threshold_usd: str = str(DEFAULT_THRESHOLD_USD)


@router.post("/run")
def post_run(db: DbSession, body: RunRequest | None = None) -> dict:
    """Fetch the provider numbers now, compare, save, and return the new check(s).

    A provider without a stored key is skipped with a friendly message. If NO provider
    could run because no key is stored at all, the answer is HTTP 400 with that message.
    """
    body = body or RunRequest()
    try:
        th = Thresholds(pct=Decimal(body.threshold_pct), usd=Decimal(body.threshold_usd))
    except InvalidOperation:
        raise HTTPException(422, "threshold_pct and threshold_usd must be numbers") from None

    results: dict[str, dict] = {}
    missing: list[str] = []
    for p in _providers(body.provider):
        try:
            run = run_reconcile(db, p, days=body.days, thresholds=th)
        except (keys.MissingKeyError, keys.KeychainUnavailableError) as exc:
            missing.append(p)
            results[p] = {"key_configured": False, "message": str(exc), "run": None}
            continue
        results[p] = {"key_configured": True, "message": None, "run": run_to_dict(run)}

    if missing and len(missing) == len(results):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "missing_key",
                "message": " ".join(r["message"] for r in results.values()),
            },
        )
    return {"providers": results}
