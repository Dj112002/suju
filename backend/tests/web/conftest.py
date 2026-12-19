"""Fixtures for the Phase 2 web tests.

Every test gets its own temporary database (from tests/conftest.py's `settings`
fixture), the Claude Code watcher is off, and the account/password are made up.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.web_settings import WebSettings
from tests.web.web_helpers import PASSWORD, USERNAME


@pytest.fixture
def web_settings(tmp_path) -> WebSettings:
    return WebSettings(
        _env_file=None,  # ignore a real backend/.env
        allowed_hosts=["testserver"],  # TestClient's host name
        pet_token_file=tmp_path / "pet_token",  # never the real ~/.suju/pet_token
        reset_code_file=tmp_path / "reset_code",  # never the real ~/.suju/reset_code
        watch_claude_code=False,
        stream_poll_seconds=0.02,
        stream_max_seconds=0.3,
    )


@pytest.fixture
def client(settings, web_settings):
    """A TestClient with the app started (lifespan ran), not logged in."""
    with TestClient(create_app(settings, web_settings)) as c:
        yield c


@pytest.fixture
def auth_client(client):
    """Logged in through the JSON API, with the CSRF header set for every request."""
    r = client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD})
    assert r.status_code == 201, r.text
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return client
