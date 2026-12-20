"""The JSON API, the live stream, the dashboard pages and the optional-router loop."""

import json
import re
import sys
import types
from datetime import date, datetime

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app import main
from app.api.schemas import DaySummaryOut
from app.collectors.claude_code_watcher import import_all
from app.reports import spent_on_day
from tests.web.web_helpers import add_event, minutes_ago


def state(c: TestClient):
    return c.app.state


@pytest.fixture
def imported(auth_client, projects_dir):
    """The synthetic Claude Code logs (tests/fixtures) imported into the app's database."""
    with state(auth_client).session_factory() as db:
        import_all(db, projects_dir, state(auth_client).book)
    return auth_client


# ---------------------------------------------------------------------------
# Summary / budget / events
# ---------------------------------------------------------------------------


def test_summary_reuses_the_day_report(imported):
    s = imported.get("/api/summary", params={"day": "2026-12-12"}).json()
    with state(imported).session_factory() as db:
        expected = spent_on_day(db, state(imported).book, day=date(2026, 12, 12))
    assert s["today"] == json.loads(DaySummaryOut.model_validate(expected).model_dump_json())
    assert s["today"]["unpriced_models"] == ["claude-imaginary-9"]
    assert len(s["daily"]) == 14
    assert s["mood"]["mood"] in {"happy", "surprised", "worried", "sleepy", "broke"}
    assert s["usd_left_total"] is None  # no credits yet
    assert set(s["burn"]) == {"last_1h_usd", "last_24h_usd", "last_7d_usd", "per_day_usd", "basis"}


def test_summary_and_budget_follow_credits(auth_client):
    with state(auth_client).session_factory() as db:
        add_event(db, when=minutes_ago(10), cost=2.0)
        add_event(db, when=minutes_ago(5), cost=1.0)
    r = auth_client.post("/api/credits", json={"provider": "anthropic", "amount_usd": 10})
    assert r.status_code == 201

    b = auth_client.get("/api/budget").json()
    (p,) = b["providers"]
    assert p["usd_left"] == pytest.approx(7.0) and p["fraction_left"] == pytest.approx(0.7)
    assert p["burn"]["last_1h_usd"] == pytest.approx(3.0)
    assert p["prompts_left"]["likely"] == 4  # $7 / $1.50 average
    assert b["usd_left_total"] == pytest.approx(7.0)

    s = auth_client.get("/api/summary").json()
    assert s["usd_left_total"] == pytest.approx(7.0)
    assert s["today"]["total_cost_usd"] == pytest.approx(3.0)
    assert s["daily"][-1]["cost_usd"] == pytest.approx(3.0)
    assert s["spent_7d_usd"] == pytest.approx(3.0)


def test_events_table(imported):
    page = imported.get("/api/events", params={"page_size": 2}).json()
    assert page["total"] == 5 and page["pages"] == 3 and len(page["items"]) == 2
    times = [e["ts"] for e in page["items"]]
    assert times == sorted(times, reverse=True)  # newest first
    assert times[0].endswith("+00:00")  # UTC, explicit

    last = imported.get("/api/events", params={"page_size": 2, "page": 3}).json()
    assert len(last["items"]) == 1

    opus = imported.get("/api/events", params={"model": "claude-opus-5-5"}).json()
    assert opus["total"] == 3
    since = imported.get("/api/events", params={"since": "2026-12-12T00:00:00Z"}).json()
    assert since["total"] == 4
    assert imported.get("/api/events", params={"page_size": 501}).status_code == 422


def test_no_prompt_text_anywhere(imported):
    """The fixtures contain marker text in prompts/responses; it must never come back."""
    for path in ("/api/events?page_size=500", "/api/summary", "/api/budget"):
        body = imported.get(path).text
        assert "SYNTHETIC" not in body and "DO-NOT-STORE" not in body, path


# ---------------------------------------------------------------------------
# Credits
# ---------------------------------------------------------------------------


def test_credits_crud(auth_client):
    r = auth_client.post(
        "/api/credits",
        json={
            "provider": "anthropic",
            "amount_usd": 4629.63,
            "paid_total_usd": 5000,
            "added_on": "2026-12-11",
            "note": "receipt #1",
        },
    )
    assert r.status_code == 201
    c = r.json()
    assert c["paid_total_usd"] == 5000 and "tax_usd" not in c  # amount paid: info only
    assert c["added_on"] == "2026-12-11"

    r = auth_client.post("/api/credits", json={"provider": "openai", "amount_usd": 5})
    assert r.json()["added_on"] == datetime.now().astimezone().date().isoformat()
    assert r.json()["paid_total_usd"] is None  # optional, not worked out

    assert len(auth_client.get("/api/credits").json()) == 2
    assert len(auth_client.get("/api/credits", params={"provider": "openai"}).json()) == 1

    r = auth_client.put(
        f"/api/credits/{c['id']}",
        json={"provider": "anthropic", "amount_usd": 10, "added_on": "2026-12-11"},
    )
    assert r.status_code == 200 and r.json()["paid_total_usd"] is None  # cleared

    assert auth_client.delete(f"/api/credits/{c['id']}").status_code == 204
    assert auth_client.delete(f"/api/credits/{c['id']}").status_code == 404
    assert (
        auth_client.put(
            "/api/credits/999", json={"provider": "openai", "amount_usd": 1}
        ).status_code
        == 404
    )
    assert len(auth_client.get("/api/credits").json()) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"provider": "anthropic", "amount_usd": 0},
        {"provider": "anthropic", "amount_usd": -5},
        {"provider": "google", "amount_usd": 5},
        {"provider": "anthropic", "amount_usd": 10, "paid_total_usd": 0},
        {"provider": "anthropic", "amount_usd": 10, "paid_total_usd": -1},
    ],
)
def test_bad_credits_are_rejected(auth_client, body):
    assert auth_client.post("/api/credits", json=body).status_code == 422


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_pet_settings(auth_client):
    s = auth_client.get("/api/settings").json()
    assert s["coat"] == "blue_grey" and s["eyes"] == "ocean_blue"  # coats.yaml defaults
    assert s["colors"] == {"furColor": "FFA7B4CB", "furShade": "B85D6B8C", "eyeColor": "FF5C8FD6"}
    assert s["message_categories"]["reminders"] is False and s["mode"] == "developer"

    r = auth_client.put(
        "/api/settings",
        json={"coat": "lavender", "message_categories": {"reminders": True}, "wander": False},
    )
    assert r.status_code == 200
    s = auth_client.get("/api/settings").json()
    assert s["coat"] == "lavender" and s["colors"]["furColor"] == "FFD9CCEE"
    assert s["message_categories"]["reminders"] is True
    assert s["message_categories"]["greeting"] is True  # merged, not replaced
    assert s["wander"] is False and s["eyes"] == "ocean_blue"  # untouched
    assert s["visible"] is True  # shown by default
    r = auth_client.put("/api/settings", json={"visible": False})  # the Show/Hide switch
    assert r.status_code == 200 and r.json()["visible"] is False and r.json()["wander"] is False

    r = auth_client.put(
        "/api/settings",
        json={"quiet_hours": {"enabled": True, "start": "22:30", "end": "06:00"}},
    )
    assert r.json()["quiet_hours"]["start"] == "22:30:00"


def test_custom_colours(auth_client):
    r = auth_client.put("/api/settings", json={"coat": "custom"})
    assert r.status_code == 422  # custom needs the colours
    r = auth_client.put(
        "/api/settings",
        json={"coat": "custom", "custom_fur_color": "ff112233", "custom_fur_shade": "B3445566"},
    )
    assert r.status_code == 200
    assert r.json()["colors"]["furColor"] == "FF112233"  # upper-cased ARGB


@pytest.mark.parametrize(
    "body",
    [
        {"coat": "rainbow"},
        {"eyes": "laser"},
        {"mode": "expert"},
        {"custom_eye_color": "#5C8FD6"},
        {"message_categories": {"shouting": True}},
        {"unknown_setting": 1},
    ],
)
def test_bad_settings_are_rejected(auth_client, body):
    assert auth_client.put("/api/settings", json=body).status_code == 422
    assert auth_client.get("/api/settings").json()["coat"] == "blue_grey"


def test_presets(auth_client):
    p = auth_client.get("/api/settings/presets").json()
    assert p["defaults"] == {"coat": "blue_grey", "eyes": "ocean_blue"}
    assert len(p["coats"]) == 7 and len(p["eyes"]) == 8


# ---------------------------------------------------------------------------
# Live stream (SSE)
# ---------------------------------------------------------------------------


def read_sse(c: TestClient, headers: dict | None = None) -> list[tuple[str, dict, str | None]]:
    """Read the whole stream (the test settings close it after 0.3 s)."""
    with c.stream("GET", "/api/stream", headers=headers or {}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        raw = r.read().decode()
    events = []
    for block in raw.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            key, _, value = line.partition(": ")
            fields[key] = value
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"]), fields.get("id")))
    return events


def test_stream_sends_new_usage(auth_client):
    with state(auth_client).session_factory() as db:
        first = add_event(db, when=minutes_ago(1), cost=0.01)
        second = add_event(db, when=minutes_ago(0), cost=0.84)

    # A browser reconnecting after `first` gets only `second`.
    events = read_sse(auth_client, {"Last-Event-ID": str(first.id)})
    assert events[0][0] == "hello" and "mood" in events[0][1]
    usage = [e for e in events if e[0] == "usage"]
    assert len(usage) == 1
    name, data, event_id = usage[0]
    assert event_id == str(second.id)
    assert data["cost_usd"] == pytest.approx(0.84)
    assert data["event"]["model"] == "claude-opus-5-5"
    assert data["mood"]["mood"] == "surprised"  # > $0.50, seconds ago (section 5 example)


def test_stream_starts_from_now(auth_client):
    with state(auth_client).session_factory() as db:
        add_event(db, when=minutes_ago(1))
    events = read_sse(auth_client)
    assert [e[0] for e in events] == ["hello"]  # old rows aren't replayed


# ---------------------------------------------------------------------------
# Pages and static files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/events", "/budget", "/settings"])
def test_pages_render_without_cdns(auth_client, path):
    r = auth_client.get(path)
    assert r.status_code == 200
    assert "/static/vendor/alpinejs-" in r.text and "/static/vendor/tailwindcss-browser-" in r.text
    # Nothing is loaded from outside: no script/stylesheet/image points at another site.
    # (Plain <a> links, like the developer credit in the footer, are allowed.)
    assert not re.search(r'(src|<link[^>]*href)="https?://', r.text)
    assert "Built by" in r.text and 'href="https://github.com/Dj112002"' in r.text
    # The LinkedIn and GitHub icons are drawn inline (SVG paths), not loaded from another site.
    assert 'd="M20.447 20.452' in r.text and 'd="M12 .297' in r.text


def test_vendored_files_are_served(client):
    for path in (
        "/static/vendor/alpinejs-3.17.6.min.js",
        "/static/vendor/tailwindcss-browser-4.3.5.js",
        "/static/js/api.js",
        "/static/js/pages.js",
        "/static/css/app.css",
    ):
        assert client.get(path).status_code == 200, path


def test_favicon_is_served_without_login(client):
    r = client.get("/favicon.ico")  # browsers ask for this on their own
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    for path in ("/static/favicon/favicon-32.png", "/static/favicon/apple-touch-icon.png"):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png", path


@pytest.mark.parametrize("path", ["/", "/events", "/budget", "/settings"])
def test_pages_link_the_favicon(auth_client, path):
    html = auth_client.get(path).text
    assert 'rel="icon"' in html and 'href="/static/favicon/favicon-32.png"' in html
    assert 'rel="apple-touch-icon"' in html


def test_no_cdn_docs_pages(client):
    assert client.get("/docs").status_code == 404  # Swagger UI would load from a CDN
    assert client.get("/openapi.json").status_code == 200


# ---------------------------------------------------------------------------
# Optional routers from other phases
# ---------------------------------------------------------------------------


def test_optional_routers(monkeypatch, settings, web_settings):
    fake = types.ModuleType("tests_fake_phase_router")
    fake.router = APIRouter(prefix="/api/fake")
    fake.router.get("")(lambda: {"fake": True})
    monkeypatch.setitem(sys.modules, "tests_fake_phase_router", fake)
    monkeypatch.setattr(
        main,
        "OPTIONAL_ROUTERS",
        {"tests_fake_phase_router": (True, {}), "tests_missing_phase_router": (True, {})},
    )
    app = main.create_app(settings, web_settings)
    assert app.state.optional_routers == ["tests_fake_phase_router"]  # missing one skipped
    with TestClient(app) as c:
        assert c.get("/api/fake").status_code == 401  # mounted behind the login
        r = c.post("/api/auth/setup", json={"username": "u", "password": "long-enough"})
        assert r.status_code == 201
        assert c.get("/api/fake").json() == {"fake": True}


def test_old_battery_topics_are_dropped_but_your_choices_kept(auth_client):
    """Settings saved before the phone app was removed still load (its battery topics go)."""
    from app.db.models_web import Setting

    saved = {"greeting": False, "charging": True, "low_battery": False, "spend": False}
    with state(auth_client).session_factory() as db:
        db.add(Setting(key="message_categories", value=saved))
        db.commit()
    cats = auth_client.get("/api/settings").json()["message_categories"]
    assert "charging" not in cats and "low_battery" not in cats
    assert cats["greeting"] is False and cats["spend"] is False  # your choices kept
    assert cats["idle"] is True  # the rest: defaults
    r = auth_client.put("/api/settings", json={"message_categories": {"charging": True}})
    assert r.status_code == 422  # can't be turned on again
