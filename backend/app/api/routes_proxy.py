"""Proxy status for the dashboard (Phase 5).

    GET /api/proxy/status  ->  {"running": true, "calls_today": 12, "cost_today_usd": 0.42, ...}

The proxy runs as its own process (`python -m app.proxy`), so "running" is found out by
asking its health URL on 127.0.0.1. "Today" is your local calendar day, like
`python -m app.cli today`. Only counts and costs are returned, never request details.

Mounted by app/main.py (Phase 2) with `app.include_router(router)`; login protection
can be added there, e.g. `include_router(router, dependencies=[Depends(...)])`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from functools import lru_cache
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.collectors.proxy import SOURCE
from app.config import get_settings
from app.db.models import UsageEvent
from app.db.session import init_db, make_engine, make_session_factory
from app.proxy.settings import ProxySettings, get_proxy_settings
from app.reports import day_bounds_utc

router = APIRouter(prefix="/api/proxy", tags=["proxy"])


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    engine = make_engine(get_settings().db_path)
    init_db(engine)
    return make_session_factory(engine)


def get_proxy_db() -> Iterator[Session]:
    """Database session for this router (tests override it with dependency_overrides)."""
    with _session_factory()() as db:
        yield db


def get_settings_for_status() -> ProxySettings:
    return get_proxy_settings()


async def proxy_is_running(settings: ProxySettings) -> bool:
    """True if the proxy answers on its health URL within half a second."""
    url = f"http://{settings.host}:{settings.port}/_suju/health"
    try:
        async with httpx.AsyncClient(timeout=0.5) as client:
            reply = await client.get(url)
        return reply.status_code == 200 and reply.json().get("service") == "suju-proxy"
    except (httpx.HTTPError, ValueError):
        return False


@router.get("/status")
async def proxy_status(
    db: Annotated[Session, Depends(get_proxy_db)],
    settings: Annotated[ProxySettings, Depends(get_settings_for_status)],
) -> dict:
    tz = datetime.now().astimezone().tzinfo
    today = datetime.now(tz).date()
    start, end = day_bounds_utc(today, tz)
    in_today = (
        UsageEvent.source == SOURCE,
        UsageEvent.ts >= start,
        UsageEvent.ts < end,
    )
    rows = db.execute(
        select(
            UsageEvent.provider,
            func.count(UsageEvent.id),
            func.coalesce(func.sum(UsageEvent.cost_usd), 0.0),
            func.sum(case((UsageEvent.cost_usd.is_(None), 1), else_=0)),
        )
        .where(*in_today)
        .group_by(UsageEvent.provider)
    ).all()
    by_provider = {
        provider: {"calls": calls, "cost_usd": round(cost, 6), "unpriced_calls": int(unpriced or 0)}
        for provider, calls, cost, unpriced in rows
    }
    last_ts = db.scalar(select(func.max(UsageEvent.ts)).where(UsageEvent.source == SOURCE))
    base = f"http://{settings.host}:{settings.port}"
    return {
        "running": await proxy_is_running(settings),
        "port": settings.port,
        "base_urls": {"anthropic": f"{base}/anthropic", "openai": f"{base}/openai/v1"},
        "day": today.isoformat(),
        "calls_today": sum(p["calls"] for p in by_provider.values()),
        "cost_today_usd": round(sum(p["cost_usd"] for p in by_provider.values()), 6),
        "unpriced_calls_today": sum(p["unpriced_calls"] for p in by_provider.values()),
        "by_provider": by_provider,
        "last_call_at": last_ts.isoformat() + "Z" if last_ts else None,  # UTC
    }
