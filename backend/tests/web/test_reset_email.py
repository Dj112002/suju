"""Reset code by email (your own Gmail + app password; app/auth/mailer.py).

No real email is sent: app.state.send_mail is replaced by a fake that keeps the messages,
and the Keychain is a dict (tests/conftest.py fake_keyring).
"""

import re
import smtplib

import pytest

from app.auth import mailer
from tests.web.test_passwords import NEW, can_log_in, form_token, logged_out
from tests.web.web_helpers import PASSWORD

GMAIL = {"address": "suju.tester@gmail.com", "app_password": "abcd efgh ijkl mnop"}


@pytest.fixture
def outbox(auth_client):
    """Captured emails: list of (config, subject, body)."""
    sent = []

    def fake_send(config, subject, body, host, port):
        assert (host, port) == ("smtp.gmail.com", 465)
        sent.append((config, subject, body))

    auth_client.app.state.send_mail = fake_send
    return sent


def failing_send(*_args):
    raise mailer.MailError("Gmail didn't accept the address / app password.")


def test_helpers():
    assert mailer.clean_app_password(" abcd efgh\tijkl mnop ") == "abcdefghijklmnop"
    assert mailer.valid_address("me@gmail.com") and not mailer.valid_address("not an email")
    assert mailer.mask("jun@gmail.com") == "j•••@gmail.com"


class FakeSMTP:
    """Stands in for smtplib.SMTP_SSL; `fail_at` picks the step that breaks."""

    fail_at = ""

    def __init__(self, *_args, **_kwargs):
        if self.fail_at == "connect":
            raise OSError("no route to host")

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def login(self, *_args):
        if self.fail_at == "login":  # what Gmail does on a wrong app password
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    def send_message(self, _msg):
        if self.fail_at == "send":
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")


@pytest.mark.parametrize(
    ("fail_at", "says"),
    [("login", "app password"), ("connect", "no internet"), ("send", "no internet")],
)
def test_send_mail_explains_the_failure(monkeypatch, fail_at, says):
    monkeypatch.setattr(FakeSMTP, "fail_at", fail_at)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    config = mailer.EmailConfig("me@gmail.com", "abcdefghijklmnop")
    with pytest.raises(mailer.MailError, match=says):
        mailer.send_mail(config, "s", "b", "smtp.gmail.com", 465)


def test_save_get_remove(auth_client, fake_keyring):
    assert auth_client.get("/api/auth/reset-email").json() == {
        "configured": False,
        "address": None,
    }
    r = auth_client.put("/api/auth/reset-email", json=GMAIL)
    assert r.status_code == 200 and r.json()["address"] == GMAIL["address"]
    assert "app_password" not in r.json()  # never sent back
    got = auth_client.get("/api/auth/reset-email").json()
    assert got == {"configured": True, "address": GMAIL["address"]}
    assert mailer.load_config().app_password == "abcdefghijklmnop"  # spaces removed

    assert auth_client.delete("/api/auth/reset-email").status_code == 204
    assert fake_keyring == {} and mailer.load_config() is None
    assert auth_client.delete("/api/auth/reset-email").status_code == 204  # twice is fine


def test_save_rejects_bad_input_and_needs_login(auth_client):
    bad = {**GMAIL, "address": "nope"}
    assert auth_client.put("/api/auth/reset-email", json=bad).status_code == 422
    short = {**GMAIL, "app_password": "a b c d e f g"}
    assert auth_client.put("/api/auth/reset-email", json=short).status_code == 422
    assert logged_out(auth_client).get("/api/auth/reset-email").status_code == 401


def test_test_email(auth_client, outbox):
    assert auth_client.post("/api/auth/reset-email/test").status_code == 400  # not set up
    auth_client.put("/api/auth/reset-email", json=GMAIL)
    assert auth_client.post("/api/auth/reset-email/test").status_code == 204
    assert outbox[0][0].address == GMAIL["address"] and outbox[0][1] == "SuJu test email"

    auth_client.app.state.send_mail = failing_send
    r = auth_client.post("/api/auth/reset-email/test")
    assert r.status_code == 502 and "app password" in r.json()["detail"]


def test_forgot_by_email(auth_client, outbox, web_settings):
    auth_client.put("/api/auth/reset-email", json=GMAIL)
    c = logged_out(auth_client)
    page = c.get("/forgot-password").text
    assert "s•••@gmail.com" in page and 'action="/forgot-password/email"' in page

    web_settings.reset_code_file.write_text("OLD\n")  # an earlier file code is replaced
    token = form_token(c)
    r = c.post("/forgot-password/email", data={"csrf_token": token})
    assert r.status_code == 200 and "Code sent to s•••@gmail.com" in r.text
    assert 'action="/reset-password"' in r.text
    assert not web_settings.reset_code_file.exists()
    code = re.search(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", outbox[0][2]).group(0)

    r = c.post("/forgot-password/email", data={"csrf_token": token})
    assert r.status_code == 429 and len(outbox) == 1  # one email per minute

    form = {"csrf_token": token, "code": code, "password": NEW, "password_confirm": NEW}
    r = c.post("/reset-password", data=form, follow_redirects=False)
    assert r.status_code == 303
    assert can_log_in(c, NEW) and not can_log_in(c, PASSWORD)


def test_forgot_by_email_errors(auth_client, outbox):
    c = logged_out(auth_client)
    token = form_token(c)
    assert 'action="/forgot-password/email"' not in c.get("/forgot-password").text
    r = c.post("/forgot-password/email", data={"csrf_token": token})
    assert r.status_code == 400  # no Gmail set up

    mailer.save_config(GMAIL["address"], GMAIL["app_password"])
    assert c.post("/forgot-password/email", data={"csrf_token": "nope"}).status_code == 403
    c.app.state.send_mail = failing_send
    r = c.post("/forgot-password/email", data={"csrf_token": token})
    assert r.status_code == 502 and "code file" in r.text
    assert 'action="/reset-password"' not in r.text  # no code was made
    assert outbox == []
