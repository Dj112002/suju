"""The desktop pet's token file (~/.suju/pet_token) and what it may read."""

import pytest
from fastapi.testclient import TestClient

from app.auth.pet_token import ensure_pet_token, file_mode
from app.main import create_app

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def pet(settings, web_settings):
    """The app started, seen from a program on this computer (loopback address)."""
    with TestClient(create_app(settings, web_settings), client=LOCAL) as c:
        yield c


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def token_of(web_settings) -> str:
    return web_settings.pet_token_file.read_text().strip()


def test_token_file_is_made_on_start_and_private(pet, web_settings):
    path = web_settings.pet_token_file
    assert path.is_file()
    assert file_mode(path) == 0o600  # only you can read it
    assert len(token_of(web_settings)) >= 40


def test_token_is_kept_repaired_and_replaced(tmp_path):
    path = tmp_path / "suju" / "pet_token"
    first = ensure_pet_token(path)
    assert file_mode(path.parent) == 0o700
    assert ensure_pet_token(path) == first  # same token on every start
    path.chmod(0o644)
    assert ensure_pet_token(path) == first and file_mode(path) == 0o600  # tightened
    path.write_text("short\n")
    second = ensure_pet_token(path)
    assert second != first and len(second) >= 40  # broken file replaced
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(RuntimeError):
        ensure_pet_token(link)


def test_pet_token_reads_summary_and_stream(pet, web_settings):
    headers = bearer(token_of(web_settings))
    r = pet.get("/api/summary", headers=headers)
    assert r.status_code == 200 and "providers" in r.json()
    r = pet.get("/api/settings", headers=headers)  # the cat follows the website's settings
    assert r.status_code == 200 and "furColor" in r.json()["colors"]
    with pet.stream("GET", "/api/stream", headers=headers) as s:
        assert s.status_code == 200
        assert s.headers["content-type"].startswith("text/event-stream")


def test_pet_token_is_read_only(pet, web_settings):
    headers = bearer(token_of(web_settings))
    assert pet.get("/api/budget", headers=headers).status_code == 401  # dashboard-only route
    assert pet.get("/api/credits", headers=headers).status_code == 401
    body = {"provider": "anthropic", "amount_usd": 5}
    assert pet.post("/api/credits", json=body, headers=headers).status_code in (401, 403)
    r = pet.put("/api/settings", json={"coat": "peach"}, headers=headers)
    assert r.status_code in (401, 403, 405)  # can read the settings, never change them
    assert pet.get("/api/settings/presets", headers=headers).status_code == 401


def test_wrong_or_missing_token_is_refused(pet):
    assert pet.get("/api/summary").status_code == 401
    assert pet.get("/api/summary", headers=bearer("x" * 43)).status_code == 401
    assert pet.get("/api/stream", headers=bearer("x" * 43)).status_code == 401


def test_token_only_works_from_this_computer(settings, web_settings):
    with TestClient(create_app(settings, web_settings), client=("192.168.1.20", 50000)) as c:
        headers = bearer(token_of(web_settings))
        assert c.get("/api/summary", headers=headers).status_code == 401
        assert c.get("/api/stream", headers=headers).status_code == 401


def test_pet_reports_activity_and_the_dashboard_mood_follows(pet, web_settings, monkeypatch):
    """Typing without prompts: the pet says "user active", so the dashboard isn't sleepy either."""
    from app.budget.mood import QuietHours

    monkeypatch.setattr(
        QuietHours, "contains", lambda self, t: False
    )  # whatever time the test runs
    headers = bearer(token_of(web_settings))
    assert (
        pet.get("/api/summary", headers=headers).json()["mood"]["mood"] == "sleepy"
    )  # no usage yet
    assert pet.post("/api/pet/activity", headers=headers).status_code == 204
    mood = pet.get("/api/summary", headers=headers).json()["mood"]
    assert mood["mood"] == "happy" and mood["reason"] == "no credits entered yet"


def test_activity_route_needs_the_pet_token_from_this_computer(pet, settings, web_settings):
    assert pet.post("/api/pet/activity").status_code == 401
    assert pet.post("/api/pet/activity", headers=bearer("x" * 43)).status_code == 401
    with TestClient(create_app(settings, web_settings), client=("192.168.1.20", 50000)) as c:
        assert (
            c.post("/api/pet/activity", headers=bearer(token_of(web_settings))).status_code == 401
        )
