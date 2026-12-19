"""POST /api/estimate (FastAPI TestClient, no real server)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_estimator
from app.estimator.store import EstimateRecord

PLAN = """# Tiny plan

| Phase | Delivers | Status |
|---|---|---|
| Setup | repo | ✅ |
| Core | parser, pricing, report | |
"""


@pytest.fixture
def client(session_factory, book):
    app = FastAPI()
    app.include_router(routes_estimator.router)

    def test_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[routes_estimator.get_estimator_db] = test_db
    app.dependency_overrides[routes_estimator.get_estimator_book] = lambda: book
    return TestClient(app)


def test_topup_plan_is_gone(client):
    assert client.post("/api/topup-plan", json={"limit_usd": 5000}).status_code == 404


def test_estimate_plan(client, session_factory):
    body = {"text": PLAN}
    r = client.post("/api/estimate", json=body)
    assert r.status_code == 200
    data = r.json()
    est = data["estimate"]
    assert est["kind"] == "plan" and est["title"] == "Tiny plan"
    assert [u["status"] for u in est["units"]] == ["done", "todo"]
    assert est["calls"] == {"low": 100, "likely": 200, "high": 400}
    head = est["headline"]
    assert head["model"] == "claude-opus-5-5"  # no history in the test database
    assert set(head["credits_usd"]) == {"low", "likely", "high"}
    assert head["tokens"]["likely"]["total"] > 0
    assert est["summary"].endswith("in credits (low / likely / high, Claude Opus 5.5).")
    assert "card_usd" not in head and "billing" not in est and "topup" not in data
    assert est["assumptions"]

    # Stored without the text.
    with session_factory() as db:
        row = db.get(EstimateRecord, data["estimate_id"])
        assert row.idea_title == "Tiny plan" and row.full_text is None


def test_estimate_idea_not_saved(client, session_factory):
    r = client.post("/api/estimate", json={"text": "Add CSV export", "save": False})
    assert r.status_code == 200
    assert r.json()["estimate_id"] is None
    assert r.json()["estimate"]["kind"] == "idea"
    with session_factory() as db:
        assert db.query(EstimateRecord).count() == 0


def test_estimate_validation(client):
    assert client.post("/api/estimate", json={"text": ""}).status_code == 422
    # Old tax / card-limit fields are refused (extra="forbid").
    assert client.post("/api/estimate", json={"text": "x", "tax_rate": 0.08}).status_code == 422
    assert client.post("/api/estimate", json={"text": "x", "card_limit_usd": 9}).status_code == 422
    # A provider with no prices yet -> a clear 400, never a $0 estimate.
    r = client.post("/api/estimate", json={"text": "x", "provider": "openai"})
    assert r.status_code == 400
    r = client.post("/api/estimate", json={"text": "x", "models": ["claude-made-up"]})
    assert r.status_code == 400
