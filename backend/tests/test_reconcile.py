"""Phase 7 reconciliation tests.

No real network and no real keys: HTTP goes through httpx.MockTransport with fake
responses shaped like the documented ones, and `keyring` is replaced by a dict.
"""

from __future__ import annotations

import itertools
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from urllib.parse import parse_qs

import httpx
import keyring
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from keyring.errors import PasswordDeleteError

from app.api import routes_reconcile
from app.collectors.reconciler import (
    ANTHROPIC_ANALYTICS_BETA,
    ANTHROPIC_VERSION,
    AnthropicReconcileClient,
    OpenAIReconcileClient,
)
from app.db.models import UsageEvent
from app.db.models_reconcile import DAY_TOTAL, ReconcileRow, ReconcileRun
from app.reconcile import __main__ as cli
from app.reconcile import keys
from app.reconcile.service import (
    Thresholds,
    is_day_complete,
    latest_run,
    run_reconcile,
    run_to_dict,
)

NOW = datetime(2026, 12, 12, 10, 0)  # naive UTC, like the app stores times
FAKE_ANTHROPIC_KEY = "sk-ant-admin01-FAKE-test-key-never-real"
FAKE_OPENAI_KEY = "sk-admin-FAKE-test-key-never-real"


# ---------------------------------------------------------------------------
# Fixtures: fake keychain + fake provider APIs
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    """Replace the OS Keychain with a dict for every test in this file."""
    store: dict[tuple[str, str], str] = {}

    def get_password(service, user):
        return store.get((service, user))

    def set_password(service, user, value):
        store[(service, user)] = value

    def delete_password(service, user):
        if (service, user) not in store:
            raise PasswordDeleteError("not found")
        del store[(service, user)]

    monkeypatch.setattr(keyring, "get_password", get_password)
    monkeypatch.setattr(keyring, "set_password", set_password)
    monkeypatch.setattr(keyring, "delete_password", delete_password)
    return store


@pytest.fixture
def with_keys(fake_keyring):
    keys.set_admin_key("anthropic", FAKE_ANTHROPIC_KEY)
    keys.set_admin_key("openai", FAKE_OPENAI_KEY)
    return fake_keyring


def _q(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.url.query.decode())


def _a_cost_row(day: str, model: str | None, cents: str, list_cents: str | None = None) -> dict:
    """One /analytics/cost row shaped like the docs (group abbreviated)."""
    return {
        "starting_at": f"{day}T00:00:00Z",
        "ending_at": f"{day}T00:00:00Z",  # not used by SuJu
        "group": {"model": model, "workspace_id": None, "api_key_id": None},
        "cost": {
            "currency": "USD",
            "amount": cents,
            "list_amount": list_cents or cents,
            "requests": None,
        },
    }


def _a_usage_row(day: str, model: str | None, total: int, requests: int) -> dict:
    return {
        "starting_at": f"{day}T00:00:00Z",
        "ending_at": f"{day}T00:00:00Z",
        "group": {"model": model},
        "usage": {
            "uncached_input_tokens": total // 2,
            "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0},
            "cache_read_input_tokens": 0,
            "output_tokens": total - total // 2,
            "total_tokens": total,
            "server_tool_use": {"web_search_requests": 0},
            "requests": requests,
        },
    }


REFRESHED = "2026-12-12T04:00:00Z"

# Cost data, split over two pages to test pagination.
A_COST_PAGE_1 = {
    "data": [
        _a_cost_row("2026-12-06", "claude-opus-5-5", "100.000000"),  # $1.00  (SuJu $1.00)
        _a_cost_row("2026-12-07", "claude-opus-5-5", "150.000000"),  # $1.50  (SuJu $2.00)
    ],
    "has_more": True,
    "next_page": "page_2_cursor",
    "data_refreshed_at": REFRESHED,
}
A_COST_PAGE_2 = {
    "data": [
        _a_cost_row("2026-12-09", "claude-haiku-5-5", "80.000000"),  # only at provider
        _a_cost_row("2026-12-10", "claude-opus-5-5", "102.000000"),  # $1.02 (SuJu $1.00)
        _a_cost_row("2026-12-11", "claude-opus-5-5", "100.000000"),  # not final yet
        _a_cost_row("2026-12-10", None, "1.500000"),  # code execution, no model
    ],
    "has_more": False,
    "next_page": None,
    "data_refreshed_at": REFRESHED,
}
A_USAGE = {
    "data": [
        _a_usage_row("2026-12-06", "claude-opus-5-5", 1000, 3),
        _a_usage_row("2026-12-07", "claude-opus-5-5", 2000, 4),
    ],
    "has_more": False,
    "next_page": None,
    "data_refreshed_at": REFRESHED,
}


def anthropic_handler(seen: list[httpx.Request], expire_once: bool = False):
    state = {"expired": False}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        q = _q(request)
        if request.url.path == "/v1/organizations/analytics/cost":
            if "page" not in q:
                return httpx.Response(200, json=A_COST_PAGE_1)
            if expire_once and not state["expired"]:
                state["expired"] = True
                return httpx.Response(410, json={"error": {"message": "cursor expired"}})
            assert q["page"] == ["page_2_cursor"]
            return httpx.Response(200, json=A_COST_PAGE_2)
        if request.url.path == "/v1/organizations/analytics/usage":
            return httpx.Response(200, json=A_USAGE)
        return httpx.Response(404, json={"error": {"message": "not found"}})

    return handler


_ids = itertools.count(1)


def add_event(db, day: str, model: str, cost: float | None, provider="anthropic", hour=12):
    db.add(
        UsageEvent(
            source="claude_code",
            provider=provider,
            model=model,
            message_id=f"msg_test_{next(_ids)}",
            ts=datetime.fromisoformat(f"{day}T{hour:02d}:00:00"),
            input_tokens=100,
            output_tokens=50,
            cost_usd=cost,
            cost_status="ok" if cost is not None else "unknown_model",
        )
    )
    db.commit()


@pytest.fixture
def anthropic_events(db):
    add_event(db, "2026-12-06", "claude-opus-5-5", 1.00)
    add_event(db, "2026-12-07", "claude-opus-5-5", 1.50)
    add_event(db, "2026-12-07", "claude-opus-5-5-20261101", 0.50)  # dated id -> same model
    add_event(db, "2026-12-08", "claude-sonnet-5-5", 0.30)  # provider never billed it
    add_event(db, "2026-12-08", "claude-mystery-9", None)  # unpriced
    add_event(db, "2026-12-10", "claude-opus-5-5", 1.00)
    add_event(db, "2026-12-11", "claude-opus-5-5", 5.00)  # lagging day
    add_event(db, "2026-12-05", "claude-opus-5-5", 9.99, hour=23)  # outside the 7-day range
    add_event(db, "2026-12-06", "gpt-6", 4.00, provider="openai")  # other provider
    return db


def _row(run: ReconcileRun, day: str, model: str) -> ReconcileRow:
    for r in run.rows:
        if r.day == date.fromisoformat(day) and r.model == model:
            return r
    raise AssertionError(f"no row {day} {model}")


# ---------------------------------------------------------------------------
# Anthropic client
# ---------------------------------------------------------------------------


def test_anthropic_fetch_sends_documented_request_and_follows_pages():
    seen: list[httpx.Request] = []
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler(seen)))
    data = AnthropicReconcileClient(FAKE_ANTHROPIC_KEY, client=client).fetch(
        date(2026, 12, 6), date(2026, 12, 12)
    )

    first = seen[0]
    assert first.url.host == "api.anthropic.com"
    assert first.headers["x-api-key"] == FAKE_ANTHROPIC_KEY
    assert first.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert first.headers["anthropic-beta"] == ANTHROPIC_ANALYTICS_BETA
    q = _q(first)
    assert q["starting_at"] == ["2026-12-06T00:00:00Z"]
    assert q["ending_at"] == ["2026-12-13T00:00:00Z"]  # exclusive end
    assert q["time_bucket_width"] == ["1d"]
    assert q["group_by[]"] == ["model"]
    assert q["limit"] == ["1000"]

    cost_calls = [r for r in seen if r.url.path.endswith("/cost")]
    assert len(cost_calls) == 2  # page 1 + page 2
    # Page 2 repeats the same parameters plus the cursor.
    assert _q(cost_calls[1])["starting_at"] == q["starting_at"]

    opus_6 = data.rows[(date(2026, 12, 6), "claude-opus-5-5")]
    assert opus_6.cost_usd == Decimal("1.00")  # 100 cents
    assert opus_6.tokens == 1000 and opus_6.requests == 3
    assert data.rows[(date(2026, 12, 10), "(no model: tools / other)")].cost_usd == Decimal("0.015")
    assert data.data_refreshed_at == datetime(2026, 12, 12, 4, 0)


def test_anthropic_expired_cursor_restarts_without_double_counting():
    seen: list[httpx.Request] = []
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler(seen, True)))
    data = AnthropicReconcileClient(FAKE_ANTHROPIC_KEY, client=client).fetch(
        date(2026, 12, 6), date(2026, 12, 12)
    )
    assert len([r for r in seen if r.url.path.endswith("/cost")]) == 4  # p1, 410, p1, p2
    assert data.rows[(date(2026, 12, 6), "claude-opus-5-5")].cost_usd == Decimal("1.00")


def test_long_ranges_are_split_into_31_day_requests():
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200, json={"data": [], "has_more": False, "next_page": None, "data_refreshed_at": None}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    AnthropicReconcileClient(FAKE_ANTHROPIC_KEY, client=client).fetch(
        date(2026, 10, 1), date(2026, 11, 9)
    )  # 40 days
    cost = [_q(r) for r in seen if r.url.path.endswith("/cost")]
    assert [(c["starting_at"][0], c["ending_at"][0]) for c in cost] == [
        ("2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z"),
        ("2026-11-01T00:00:00Z", "2026-11-10T00:00:00Z"),
    ]


def test_rate_limit_is_retried_politely():
    calls = {"n": 0}
    slept: list[float] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "3"})
        return httpx.Response(
            200, json={"data": [], "has_more": False, "next_page": None, "data_refreshed_at": None}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    AnthropicReconcileClient(FAKE_ANTHROPIC_KEY, client=client, sleep=slept.append).fetch(
        date(2026, 12, 1), date(2026, 12, 1)
    )
    assert slept == [3.0]


# ---------------------------------------------------------------------------
# Comparing and storing
# ---------------------------------------------------------------------------


def test_run_flags_differences_and_marks_lagging_days(anthropic_events, with_keys):
    db = anthropic_events
    seen: list[httpx.Request] = []
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler(seen)))
    run = run_reconcile(db, "anthropic", days=7, now=NOW, http_client=client)

    assert run.status == "ok"
    assert (run.first_day, run.last_day) == (date(2026, 12, 6), date(2026, 12, 12))

    assert _row(run, "2026-12-06", "claude-opus-5-5").status == "match"

    m = _row(run, "2026-12-07", "claude-opus-5-5")  # $2.00 vs $1.50
    assert (m.status, m.flagged) == ("mismatch", True)
    assert m.diff_usd == Decimal("0.50") and m.diff_pct == Decimal("33.33")
    assert m.suju_messages == 2  # dated model id was merged
    assert "HIGHER" in m.explanation and "subscription" in m.explanation

    s = _row(run, "2026-12-08", "claude-sonnet-5-5")
    assert (s.status, s.flagged) == ("suju_only", True)
    assert "Claude subscription" in s.explanation

    unpriced = _row(run, "2026-12-08", "claude-mystery-9")
    assert unpriced.flagged and unpriced.suju_unpriced == 1
    assert "prices.yaml" in unpriced.explanation

    p = _row(run, "2026-12-09", "claude-haiku-5-5")
    assert (p.status, p.flagged) == ("provider_only", True)
    assert p.provider_cost_usd == Decimal("0.80") and "another computer" in p.explanation

    small = _row(run, "2026-12-10", "claude-opus-5-5")  # 2 cents off: under $0.05
    assert (small.status, small.flagged) == ("match", False)

    lag = _row(run, "2026-12-11", "claude-opus-5-5")  # $5 vs $1 but not final yet
    assert (lag.status, lag.flagged, lag.complete) == ("incomplete", False, False)
    assert _row(run, "2026-12-12", DAY_TOTAL).status == "incomplete"
    assert run.incomplete_days == 2

    # Totals cover the 5 final days only, and only Anthropic events in range.
    assert run.suju_total_usd == Decimal("4.30")  # 1 + 2 + 0.30 + 1
    assert run.provider_total_usd == Decimal("4.335")  # 1 + 1.5 + 0.8 + 1.02 + 0.015
    assert run.flagged_count == 4  # mismatch, suju_only x2, provider_only
    assert run.provider_data_refreshed_at == datetime(2026, 12, 12, 4, 0)

    # Saved, with exact decimals after a reload.
    db.expire_all()
    again = latest_run(db, "anthropic")
    assert again.id == run.id
    assert _row(again, "2026-12-07", "claude-opus-5-5").diff_usd == Decimal("0.50")
    as_json = json.dumps(run_to_dict(again))
    assert FAKE_ANTHROPIC_KEY not in as_json


def test_custom_thresholds(anthropic_events, with_keys):
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler([])))
    run = run_reconcile(
        anthropic_events,
        "anthropic",
        days=7,
        now=NOW,
        http_client=client,
        thresholds=Thresholds(pct=Decimal("50"), usd=Decimal("0.01")),
    )
    assert _row(run, "2026-12-07", "claude-opus-5-5").status == "match"  # 33 % < 50 %


def test_day_complete_rules():
    refreshed = datetime(2026, 12, 12, 4, 0)
    assert is_day_complete(date(2026, 12, 10), NOW, refreshed)
    assert not is_day_complete(date(2026, 12, 11), NOW, refreshed)  # < 24 h since it ended
    assert not is_day_complete(date(2026, 12, 12), NOW, None)  # today
    # Provider says its data stops early -> older day still not final.
    assert not is_day_complete(date(2026, 12, 9), NOW, datetime(2026, 12, 9, 18, 0))


def test_missing_key_gives_friendly_message(db):
    with pytest.raises(keys.MissingKeyError) as exc:
        run_reconcile(db, "anthropic", now=NOW)
    msg = str(exc.value)
    assert "Admin API key" in msg and "python -m app.reconcile set-key anthropic" in msg
    assert db.query(ReconcileRun).count() == 0


def test_rejected_key_is_saved_as_error_without_the_key(db, with_keys):
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run = run_reconcile(db, "anthropic", now=NOW, http_client=client)
    assert run.status == "error"
    assert "ADMIN key" in run.error and FAKE_ANTHROPIC_KEY not in run.error
    assert run.rows == []


def test_network_error_is_friendly(db, with_keys):
    def handler(request):
        raise httpx.ConnectError("boom")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    run = run_reconcile(db, "anthropic", now=NOW, http_client=client)
    assert run.status == "error" and "internet connection" in run.error


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------

DEC_6 = int(datetime(2026, 12, 6, tzinfo=UTC).timestamp())
DEC_7 = int(datetime(2026, 12, 7, tzinfo=UTC).timestamp())


def _o_cost(value, line_item, model):
    return {
        "object": "organization.costs.result",
        "amount": {"value": value, "currency": "usd"},
        "line_item": line_item,
        "model": model,
        "project_id": None,
    }


def openai_handler(seen):
    def handler(request):
        seen.append(request)
        q = _q(request)
        if request.url.path == "/v1/organization/costs":
            if "page" not in q:
                return httpx.Response(
                    200,
                    json={
                        "object": "page",
                        "data": [
                            {
                                "object": "bucket",
                                "start_time": DEC_6,
                                "end_time": DEC_7,
                                "results": [
                                    _o_cost(0.1, "gpt-6, input_tokens", "gpt-6"),
                                    _o_cost(0.2, "gpt-6, output_tokens", None),
                                ],
                            }
                        ],
                        "has_more": True,
                        "next_page": "page_AAA",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "object": "page",
                    "data": [
                        {
                            "object": "bucket",
                            "start_time": DEC_7,
                            "end_time": DEC_7 + 86400,
                            "results": [_o_cost(1.25, "gpt-6-mini, input_tokens", "gpt-6-mini")],
                        }
                    ],
                    "has_more": False,
                    "next_page": None,
                },
            )
        if request.url.path == "/v1/organization/usage/completions":
            return httpx.Response(
                200,
                json={
                    "object": "page",
                    "data": [
                        {
                            "object": "bucket",
                            "start_time": DEC_6,
                            "end_time": DEC_7,
                            "results": [
                                {
                                    "object": "organization.usage.completions.result",
                                    "input_tokens": 1000,
                                    "output_tokens": 500,
                                    "num_model_requests": 7,
                                    "model": "gpt-6",
                                }
                            ],
                        }
                    ],
                    "has_more": False,
                    "next_page": None,
                },
            )
        return httpx.Response(404)

    return handler


def test_openai_fetch_parses_costs_and_usage_exactly():
    seen: list[httpx.Request] = []
    client = httpx.Client(transport=httpx.MockTransport(openai_handler(seen)))
    data = OpenAIReconcileClient(FAKE_OPENAI_KEY, client=client).fetch(
        date(2026, 12, 6), date(2026, 12, 7)
    )
    assert seen[0].headers["authorization"] == f"Bearer {FAKE_OPENAI_KEY}"
    q = _q(seen[0])
    assert q["start_time"] == [str(DEC_6)] and q["bucket_width"] == ["1d"]
    assert q["group_by"] == ["line_item"]
    assert _q(seen[1])["page"] == ["page_AAA"]

    gpt6 = data.rows[(date(2026, 12, 6), "gpt-6")]
    assert gpt6.cost_usd == Decimal("0.3")  # 0.1 + 0.2 exactly, model taken from line_item
    assert gpt6.tokens == 1500 and gpt6.requests == 7
    assert data.rows[(date(2026, 12, 7), "gpt-6-mini")].cost_usd == Decimal("1.25")
    assert data.data_refreshed_at is None


def test_openai_run_compares(db, with_keys):
    add_event(db, "2026-12-06", "gpt-6", 0.30, provider="openai")
    client = httpx.Client(transport=httpx.MockTransport(openai_handler([])))
    run = run_reconcile(db, "openai", days=7, now=NOW, http_client=client)
    assert _row(run, "2026-12-06", "gpt-6").status == "match"
    mini = _row(run, "2026-12-07", "gpt-6-mini")
    assert mini.status == "provider_only"
    assert "subscription" not in mini.explanation  # Claude-only hint


# ---------------------------------------------------------------------------
# Keys + CLI
# ---------------------------------------------------------------------------


def test_cli_set_key_stores_in_keychain_and_never_prints_it(monkeypatch, capsys, fake_keyring):
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: FAKE_ANTHROPIC_KEY)
    assert cli.main(["set-key", "anthropic"]) == 0
    assert fake_keyring[("suju", "anthropic-admin-key")] == FAKE_ANTHROPIC_KEY
    out = capsys.readouterr().out
    assert FAKE_ANTHROPIC_KEY not in out and "Warning" not in out

    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "sk-ant-api03-normal-key")
    assert cli.main(["set-key", "anthropic"]) == 0
    assert "doesn't look like" in capsys.readouterr().out

    assert cli.main(["delete-key", "anthropic"]) == 0
    assert keys.get_admin_key("anthropic") is None
    assert cli.main(["delete-key", "anthropic"]) == 0
    assert "No anthropic key" in capsys.readouterr().out


def test_cli_without_keys_explains_what_to_do(settings, capsys):
    assert cli.main(["--days", "3"], settings=settings) == 1
    out = capsys.readouterr().out
    assert "set-key anthropic" in out and "set-key openai" in out


def test_cli_run_and_show(settings, with_keys, capsys, monkeypatch):
    from app.reconcile import service

    monkeypatch.setattr(service, "utcnow", lambda: NOW)
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler([])))
    code = cli.main(
        ["--days", "7", "--provider", "anthropic"], settings=settings, http_client=client
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "ONLY AT PROVIDER" in out and "not final yet" in out
    assert "tax" in out
    assert FAKE_ANTHROPIC_KEY not in out

    assert cli.main(["show", "--provider", "anthropic"], settings=settings) == 0
    assert "SuJu vs anthropic" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# API router
# ---------------------------------------------------------------------------


@pytest.fixture
def api(session_factory, monkeypatch):
    def get_db():
        with session_factory() as s:
            yield s

    app = FastAPI()
    app.include_router(routes_reconcile.router)
    app.dependency_overrides[routes_reconcile.get_reconcile_db] = get_db
    client = httpx.Client(transport=httpx.MockTransport(anthropic_handler([])))
    monkeypatch.setattr(
        routes_reconcile, "run_reconcile", partial(run_reconcile, now=NOW, http_client=client)
    )
    return TestClient(app)


def test_api_missing_key_is_400_with_message(api):
    resp = api.post("/api/reconcile/run", json={"provider": "anthropic"})
    assert resp.status_code == 400
    assert "set-key anthropic" in resp.json()["detail"]["message"]

    latest = api.get("/api/reconcile/latest").json()["providers"]
    assert latest["anthropic"] == {
        "key_configured": False,
        "key_help": keys.KEY_HELP["anthropic"],
        "run": None,
    }


def test_api_run_then_latest(api, with_keys, db):
    add_event(db, "2026-12-08", "claude-sonnet-5-5", 0.30)
    resp = api.post("/api/reconcile/run", json={"provider": "anthropic", "days": 7})
    assert resp.status_code == 200
    run = resp.json()["providers"]["anthropic"]["run"]
    assert run["status"] == "ok" and run["incomplete_days"] == 2
    flagged = [r for r in run["rows"] if r["flagged"]]
    assert {r["status"] for r in flagged} >= {"suju_only", "provider_only"}

    latest = api.get("/api/reconcile/latest", params={"provider": "anthropic"}).json()
    assert latest["providers"]["anthropic"]["key_configured"] is True
    assert latest["providers"]["anthropic"]["run"]["id"] == run["id"]
    assert "openai" not in latest["providers"]


def test_api_uses_the_main_apps_session_factory(tmp_path):
    """Without overrides, the router uses app.state.session_factory and creates its tables."""
    from app.db.session import make_engine, make_session_factory

    engine = make_engine(tmp_path / "main.db")  # no tables created yet
    app = FastAPI()
    app.state.session_factory = make_session_factory(engine)
    app.include_router(routes_reconcile.router)
    resp = TestClient(app).get("/api/reconcile/latest")
    assert resp.status_code == 200
    assert resp.json()["providers"]["openai"]["run"] is None
