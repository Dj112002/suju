"""Helpers for the Phase 2 web tests (the fixtures are in conftest.py next to this file)."""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta

from app.db.models import UsageEvent, utcnow

USERNAME = "tester"
PASSWORD = "not-a-real-password"
_ids = itertools.count(1)


def add_event(
    db,
    *,
    when: datetime | None = None,
    cost: float | None = 0.01,
    model: str = "claude-opus-5-5",
    provider: str = "anthropic",
    seen_at: datetime | None = None,
    **tokens: int,
) -> UsageEvent:
    """Insert one synthetic usage row (times are naive UTC, like the real ones)."""
    when = when or utcnow()
    event = UsageEvent(
        source="test",
        provider=provider,
        model=model,
        message_id=f"msg_test_{next(_ids)}",
        session_id="session-test",
        project="-Users-test-demo",
        ts=when,
        cost_usd=cost,
        cost_status="ok" if cost is not None else "unknown_model",
        price_version="test" if cost is not None else None,
        created_at=seen_at or when,
        **tokens,
    )
    db.add(event)
    db.commit()
    return event


def minutes_ago(n: float) -> datetime:
    return utcnow() - timedelta(minutes=n)
