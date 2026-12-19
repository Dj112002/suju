"""GET /api/proxy/status (the router Phase 2 mounts)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_proxy
from app.db.models import UsageEvent, utcnow
from tests.proxy_helpers import make_settings


def _event(message_id, provider="openai", cost=0.25, source="proxy", age=timedelta(0)):
    return UsageEvent(
        source=source,
        provider=provider,
        model="gpt-5.4",
        message_id=message_id,
        ts=utcnow() - age,
        cost_usd=cost,
        cost_status="ok" if cost is not None else "unknown_model",
    )


def _client(session_factory, port):
    app = FastAPI()
    app.include_router(routes_proxy.router)

    def db_override():
        with session_factory() as db:
            yield db

    app.dependency_overrides[routes_proxy.get_proxy_db] = db_override
    app.dependency_overrides[routes_proxy.get_settings_for_status] = lambda: make_settings(
        port=port
    )
    return TestClient(app)


def test_status_counts_todays_proxy_calls(session_factory, monkeypatch):
    with session_factory() as db:
        db.add_all(
            [
                _event("a", cost=0.25),
                _event("b", provider="anthropic", cost=0.5),
                _event("c", cost=None),  # unknown model: counted, not priced
                _event("d", source="claude_code"),  # not a proxy call
                _event("e", age=timedelta(days=3)),  # not today
            ]
        )
        db.commit()

    async def fake_running(settings):
        return True

    monkeypatch.setattr(routes_proxy, "proxy_is_running", fake_running)
    with _client(session_factory, 8766) as client:
        data = client.get("/api/proxy/status").json()

    assert data["running"] is True
    assert data["calls_today"] == 3
    assert data["cost_today_usd"] == 0.75
    assert data["unpriced_calls_today"] == 1
    assert data["by_provider"]["anthropic"] == {"calls": 1, "cost_usd": 0.5, "unpriced_calls": 0}
    assert data["base_urls"]["openai"] == "http://127.0.0.1:8766/openai/v1"
    assert data["last_call_at"].endswith("Z")


def test_status_when_proxy_is_not_running(session_factory):
    import socket

    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with _client(session_factory, port) as client:
        data = client.get("/api/proxy/status").json()
    assert data["running"] is False
    assert data["calls_today"] == 0 and data["last_call_at"] is None
