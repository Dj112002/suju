"""Login, sessions, CSRF and the other web-security rules (Architecture.md section 7)."""

import re
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.auth.sessions import (
    SESSION_COOKIE,
    authenticate,
    create_account,
    load_session,
    start_session,
)
from app.db.models import utcnow
from app.db.models_web import User, WebSession
from app.web_settings import WebSettings
from tests.web.web_helpers import PASSWORD, USERNAME


def hidden_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "form has no csrf_token field"
    return match.group(1)


# ---------------------------------------------------------------------------
# First run and forms
# ---------------------------------------------------------------------------


def test_first_run_sends_you_to_setup(client):
    assert client.get("/api/auth/status").json() == {
        "has_account": False,
        "logged_in": False,
        "username": None,
        "csrf_token": None,
    }
    for path in ("/", "/events", "/budget", "/settings", "/login"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup", path


def test_setup_form_creates_account_and_logs_in(client):
    page = client.get("/setup")
    assert page.status_code == 200 and "Create your account" in page.text
    token = hidden_csrf(page.text)

    form = {"username": USERNAME, "password": PASSWORD, "csrf_token": token}
    r = client.post("/setup", data={**form, "password_confirm": "something-else"})
    assert r.status_code == 400 and "different" in r.text

    r = client.post("/setup", data={**form, "password_confirm": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert SESSION_COOKIE in r.cookies

    home = client.get("/")
    assert home.status_code == 200
    assert USERNAME in home.text and 'name="csrf-token"' in home.text
    # Once an account exists, setup is closed.
    assert client.get("/setup", follow_redirects=False).headers["location"] == "/login"


def test_setup_form_needs_its_csrf_token(client):
    client.get("/setup")  # sets the pre-login CSRF cookie
    r = client.post(
        "/setup",
        data={"username": USERNAME, "password": PASSWORD, "password_confirm": PASSWORD},
    )
    assert r.status_code == 403
    assert client.get("/api/auth/status").json()["has_account"] is False


def test_setup_rejects_short_password(client):
    token = hidden_csrf(client.get("/setup").text)
    r = client.post(
        "/setup",
        data={
            "username": USERNAME,
            "password": "short",
            "password_confirm": "short",
            "csrf_token": token,
        },
    )
    assert r.status_code == 400
    assert (
        client.post("/api/auth/setup", json={"username": "x", "password": "short"}).status_code
        == 422
    )


def test_login_form(auth_client):
    auth_client.post("/api/auth/logout")
    page = auth_client.get("/login")
    token = hidden_csrf(page.text)
    bad = auth_client.post(
        "/login", data={"username": USERNAME, "password": "wrong-password", "csrf_token": token}
    )
    assert bad.status_code == 401 and "Wrong username or password" in bad.text
    ok = auth_client.post(
        "/login",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token},
        follow_redirects=False,
    )
    assert ok.status_code == 303 and ok.headers["location"] == "/"
    assert auth_client.get("/", follow_redirects=False).status_code == 200


def test_logout_form_needs_csrf(auth_client):
    csrf = auth_client.headers.pop("X-CSRF-Token")
    # Without the token nothing happens (another site can't log you out)...
    auth_client.post("/logout", data={}, follow_redirects=False)
    assert auth_client.get("/api/summary").status_code == 200
    # ...with it, you're logged out.
    r = auth_client.post("/logout", data={"csrf_token": csrf}, follow_redirects=False)
    assert r.headers["location"] == "/login"
    assert auth_client.get("/api/summary").status_code == 401


# ---------------------------------------------------------------------------
# JSON API login
# ---------------------------------------------------------------------------


def test_only_one_account(auth_client):
    r = auth_client.post("/api/auth/setup", json={"username": "other", "password": PASSWORD})
    assert r.status_code == 409


def test_password_is_stored_as_argon2_hash(auth_client):
    with auth_client.app.state.session_factory() as db:
        user = db.scalar(select(User))
        assert user.password_hash.startswith("$argon2id$")
        assert PASSWORD not in user.password_hash
        # Only the SHA-256 of the session token is stored, never the cookie value.
        cookie = auth_client.cookies.get(SESSION_COOKIE)
        stored = db.scalar(select(WebSession))
        assert cookie and stored.token_hash != cookie and len(stored.token_hash) == 64


def test_login_logout_api(auth_client):
    assert auth_client.get("/api/summary").status_code == 200
    old_cookie = auth_client.cookies.get(SESSION_COOKIE)

    assert auth_client.post("/api/auth/logout").status_code == 204
    assert auth_client.get("/api/summary").status_code == 401

    # The old cookie is dead (server-side session deleted), even if a browser kept it.
    auth_client.cookies.set(SESSION_COOKIE, old_cookie)
    assert auth_client.get("/api/summary").status_code == 401

    bad = auth_client.post("/api/auth/login", json={"username": USERNAME, "password": "nope"})
    assert bad.status_code == 401
    bad = auth_client.post("/api/auth/login", json={"username": "nobody", "password": PASSWORD})
    assert bad.status_code == 401

    ok = auth_client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["username"] == USERNAME
    status = auth_client.get("/api/auth/status").json()
    assert status["logged_in"] and status["csrf_token"] == ok.json()["csrf_token"]


def test_api_needs_login(client):
    for path in ("/api/summary", "/api/budget", "/api/events", "/api/credits", "/api/settings"):
        assert client.get(path).status_code == 401, path
    assert client.get("/api/stream").status_code == 401
    assert client.get("/api/health").json() == {"ok": True}  # the only public one


def test_api_login_ignores_form_posts(auth_client):
    """A cross-site HTML form can't post JSON, so it can't use the JSON login."""
    auth_client.post("/api/auth/logout")
    r = auth_client.post("/api/auth/login", data={"username": USERNAME, "password": PASSWORD})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# CSRF, origin, host
# ---------------------------------------------------------------------------

CREDIT = {"provider": "anthropic", "amount_usd": 10}


def test_changes_need_the_csrf_token(auth_client):
    token = auth_client.headers.pop("X-CSRF-Token")
    assert auth_client.post("/api/credits", json=CREDIT).status_code == 403
    r = auth_client.post("/api/credits", json=CREDIT, headers={"X-CSRF-Token": "wrong"})
    assert r.status_code == 403
    assert auth_client.get("/api/credits").status_code == 200  # reading needs no token
    r = auth_client.post("/api/credits", json=CREDIT, headers={"X-CSRF-Token": token})
    assert r.status_code == 201


def test_cross_site_requests_are_blocked(auth_client):
    r = auth_client.post("/api/credits", json=CREDIT, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = auth_client.post("/api/credits", json=CREDIT, headers={"Origin": "null"})
    assert r.status_code == 403
    r = auth_client.post("/api/credits", json=CREDIT, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = auth_client.post("/api/credits", json=CREDIT, headers={"Origin": "http://testserver"})
    assert r.status_code == 201


def test_unknown_host_names_are_rejected(client):
    """Blocks DNS rebinding: a web page whose domain points at 127.0.0.1."""
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_security_headers(client):
    r = client.get("/api/health")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


def test_server_must_listen_on_loopback():
    assert WebSettings(_env_file=None, host="127.0.0.1").host == "127.0.0.1"
    assert WebSettings(_env_file=None, host="localhost").host == "localhost"
    for host in ("0.0.0.0", "192.168.1.10", "example.com"):
        with pytest.raises(ValidationError):
            WebSettings(_env_file=None, host=host)


# ---------------------------------------------------------------------------
# Session expiry (plain functions, with a fake clock)
# ---------------------------------------------------------------------------


def test_sessions_expire(db):
    web = WebSettings(_env_file=None, session_idle_minutes=30, session_max_hours=2)
    user = create_account(db, USERNAME, PASSWORD)
    assert authenticate(db, USERNAME, PASSWORD) is not None
    assert authenticate(db, USERNAME, "wrong") is None

    token, _ = start_session(db, user, web)
    now = utcnow()
    assert load_session(db, token, web, now=now + timedelta(minutes=20)).username == USERNAME
    # Idle for more than 30 min after the last use -> gone.
    assert load_session(db, token, web, now=now + timedelta(minutes=55)) is None

    token, _ = start_session(db, user, web)
    t = utcnow()
    for minutes in range(20, 120, 20):  # keep using it every 20 minutes...
        assert load_session(db, token, web, now=t + timedelta(minutes=minutes)) is not None
    # ...but after 2 hours it ends anyway.
    assert load_session(db, token, web, now=t + timedelta(minutes=121)) is None
    assert load_session(db, None, web) is None
    assert load_session(db, "made-up-token", web) is None
