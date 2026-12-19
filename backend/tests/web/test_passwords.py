"""Change password (Settings) and forgotten password (login page -> reset code file)."""

import re
from datetime import timedelta

from app.auth import reset
from app.auth.pet_token import file_mode
from app.auth.sessions import load_session, start_session
from app.db.models import utcnow
from app.db.models_web import User
from tests.web.web_helpers import PASSWORD, USERNAME

NEW = "a-brand-new-password"


def app_state(c):
    return c.app.state


def other_session(c):
    """Log in from a 'second browser' (straight in the database); returns its token."""
    with app_state(c).session_factory() as db:
        user = db.query(User).one()
        token, _ = start_session(db, user, app_state(c).web_settings)
    return token


def still_valid(c, token) -> bool:
    with app_state(c).session_factory() as db:
        return load_session(db, token, app_state(c).web_settings) is not None


def can_log_in(c, password) -> bool:
    r = c.post("/api/auth/login", json={"username": USERNAME, "password": password})
    return r.status_code == 200


def form_token(c, path="/forgot-password") -> str:
    html = c.get(path).text
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def read_code(web_settings) -> str:
    return web_settings.reset_code_file.read_text().splitlines()[0]


# ---------------------------------------------------------------------------
# Settings -> Change password
# ---------------------------------------------------------------------------


def test_change_password(auth_client):
    second = other_session(auth_client)
    body = {"current_password": "wrong-password", "new_password": NEW}
    r = auth_client.post("/api/auth/password", json=body)
    assert r.status_code == 400 and "current password is wrong" in r.json()["detail"]
    assert still_valid(auth_client, second)

    body = {"current_password": PASSWORD, "new_password": NEW}
    assert auth_client.post("/api/auth/password", json=body).status_code == 204
    assert auth_client.get("/api/summary").status_code == 200  # this browser stays in
    assert not still_valid(auth_client, second)  # other browsers are logged out
    assert not can_log_in(auth_client, PASSWORD)
    assert can_log_in(auth_client, NEW)


def test_change_password_rules(auth_client, client):
    short = {"current_password": PASSWORD, "new_password": "short"}
    assert auth_client.post("/api/auth/password", json=short).status_code == 422
    auth_client.headers.pop("X-CSRF-Token")
    body = {"current_password": PASSWORD, "new_password": NEW}
    assert auth_client.post("/api/auth/password", json=body).status_code == 403  # CSRF
    auth_client.cookies.clear()
    assert auth_client.post("/api/auth/password", json=body).status_code == 401


def test_settings_page_has_the_form(auth_client):
    html = auth_client.get("/settings").text
    assert 'x-data="changePassword"' in html and "Change password" in html


# ---------------------------------------------------------------------------
# Login page -> Forgot password?
# ---------------------------------------------------------------------------


def logged_out(auth_client):
    """The account exists; now act as a browser that forgot the password."""
    auth_client.cookies.clear()
    auth_client.headers.pop("X-CSRF-Token", None)
    return auth_client


def test_login_page_links_to_forgot_password(auth_client):
    c = logged_out(auth_client)
    assert 'href="/forgot-password"' in c.get("/login").text


def test_forgot_password_flow(auth_client, web_settings):
    second = other_session(auth_client)
    c = logged_out(auth_client)
    page = c.get("/forgot-password")
    assert page.status_code == 200 and str(web_settings.reset_code_file) in page.text
    assert 'action="/reset-password"' not in page.text  # step 2 only after a code exists

    token = form_token(c)
    r = c.post("/forgot-password", data={"csrf_token": token})
    assert r.status_code == 200 and 'action="/reset-password"' in r.text
    path = web_settings.reset_code_file
    assert file_mode(path) == 0o600  # only you can read it
    code = read_code(web_settings)
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", code)

    form = {"csrf_token": token, "password": NEW, "password_confirm": NEW}
    r = c.post("/reset-password", data={**form, "code": "WRNG-CODE-XXXX"})
    assert r.status_code == 400 and "4 tries left" in r.text
    r = c.post("/reset-password", data={**form, "code": code.lower()}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"  # logged in with the new one
    assert c.get("/api/summary").status_code == 200
    assert not path.exists()  # the code file is removed
    assert not still_valid(c, second)  # every old session is logged out
    assert can_log_in(c, NEW) and not can_log_in(c, PASSWORD)

    c.cookies.clear()
    r = c.post("/reset-password", data={**form, "code": code})  # works only once
    assert r.status_code in (400, 403)


def test_reset_needs_the_form_token_and_matching_passwords(auth_client, web_settings):
    c = logged_out(auth_client)
    assert c.post("/forgot-password", data={"csrf_token": "nope"}).status_code == 403
    assert not web_settings.reset_code_file.exists()
    token = form_token(c)
    c.post("/forgot-password", data={"csrf_token": token})
    code = read_code(web_settings)
    r = c.post(
        "/reset-password",
        data={"csrf_token": token, "code": code, "password": NEW, "password_confirm": NEW + "x"},
    )
    assert r.status_code == 400 and "different" in r.text
    assert can_log_in(c, PASSWORD)  # nothing changed


def test_five_wrong_tries_throw_the_code_away(auth_client, web_settings):
    c = logged_out(auth_client)
    token = form_token(c)
    c.post("/forgot-password", data={"csrf_token": token})
    code = read_code(web_settings)
    form = {"csrf_token": token, "password": NEW, "password_confirm": NEW}
    for _ in range(reset.MAX_TRIES):
        c.post("/reset-password", data={**form, "code": "AAAA-AAAA-AAAA"})
    r = c.post("/reset-password", data={**form, "code": code})
    assert r.status_code == 400 and "Make a new code" in r.text
    assert can_log_in(c, PASSWORD)


def test_codes_expire_and_work_once(tmp_path):
    now = utcnow()
    pending = reset.issue_code(tmp_path / "code", minutes=10, now=now)
    code = (tmp_path / "code").read_text().splitlines()[0]
    assert reset.check_code(pending, code, now + timedelta(minutes=11)) == (False, None)
    pending = reset.issue_code(tmp_path / "code", minutes=10, now=now)
    code = (tmp_path / "code").read_text().splitlines()[0]
    assert reset.check_code(pending, f" {code.lower()} ", now)[0] is True
    assert reset.check_code(None, code, now) == (False, None)


def test_logged_in_users_change_it_in_settings(auth_client):
    r = auth_client.get("/forgot-password", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings"
