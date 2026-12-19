"""Accounts and login sessions (plain functions, no FastAPI here, so they're easy to test).

How a login works:
  1. `authenticate()` checks the password against the argon2 hash.
  2. `start_session()` makes a random token. The browser gets the token in an HttpOnly
     cookie; the database gets only its SHA-256 (plus a CSRF token for forms).
  3. On every request `load_session()` finds the row by the cookie's hash and checks
     that it hasn't expired (idle timeout and absolute timeout, from WebSettings).
  4. `end_session()` deletes the row (logout), so the old cookie is useless.

Flask's default session is a *signed cookie*; this is a *server-side session*
(like Flask-Session), which is what lets logout really log you out.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.db.models import utcnow
from app.db.models_web import User, WebSession
from app.web_settings import WebSettings

SESSION_COOKIE = "suju_session"
# Before login there is no session yet, so the login/setup forms use a
# "double-submit" CSRF cookie: the same random value in a cookie and a hidden field.
PRELOGIN_CSRF_COOKIE = "suju_csrf"

# Only write last_seen when it is older than this (saves a DB write per request).
_TOUCH_EVERY = timedelta(seconds=60)

USERNAME_MAX = 50
PASSWORD_MIN = 8


class AccountExistsError(Exception):
    """SuJu has one local account; setup refuses to make a second one."""


@dataclass(frozen=True)
class CurrentUser:
    """Who is logged in for this request (what the route functions receive)."""

    user_id: int
    username: str
    session_id: int
    csrf_token: str


def new_token() -> str:
    """A random, URL-safe token (256 bits)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def tokens_match(a: str | None, b: str | None) -> bool:
    """Constant-time comparison (doesn't leak how many characters matched)."""
    return bool(a) and bool(b) and secrets.compare_digest(str(a), str(b))


# ---------------------------------------------------------------------------
# Account
# ---------------------------------------------------------------------------


def has_account(db: Session) -> bool:
    return (db.scalar(select(func.count()).select_from(User)) or 0) > 0


def create_account(db: Session, username: str, password: str) -> User:
    """First-run setup. Raises AccountExistsError if an account already exists."""
    if has_account(db):
        raise AccountExistsError
    user = User(username=username, password_hash=hash_password(password))
    db.add(user)
    db.commit()
    return user


def authenticate(db: Session, username: str, password: str) -> User | None:
    """The user if the username + password are right, else None."""
    user = db.scalar(select(User).where(User.username == username))
    if not verify_password(user.password_hash if user else None, password):
        return None
    assert user is not None
    if needs_rehash(user.password_hash):  # argon2 defaults got stronger since last login
        user.password_hash = hash_password(password)
        db.commit()
    return user


def change_password(
    db: Session, user_id: int, current: str, new: str, keep_session_id: int
) -> bool:
    """Settings -> Change password. False if `current` is wrong. Logs out every OTHER
    session (other browsers), keeps this one."""
    user = db.get(User, user_id)
    if user is None or not verify_password(user.password_hash, current):
        return False
    user.password_hash = hash_password(new)
    db.execute(
        delete(WebSession).where(WebSession.user_id == user.id, WebSession.id != keep_session_id)
    )
    db.commit()
    return True


def reset_password(db: Session, new: str) -> User | None:
    """Forgotten password (after the reset code was checked): set a new password for the
    one account and log out every session. None if there is no account."""
    user = db.scalar(select(User).order_by(User.id))
    if user is None:
        return None
    user.password_hash = hash_password(new)
    db.execute(delete(WebSession).where(WebSession.user_id == user.id))
    db.commit()
    return user


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def start_session(db: Session, user: User, settings: WebSettings) -> tuple[str, WebSession]:
    """Log `user` in. Returns (cookie token, session row). Also clears expired sessions."""
    now = utcnow()
    _delete_expired(db, settings, now)
    token = new_token()
    row = WebSession(
        token_hash=hash_token(token),
        user_id=user.id,
        csrf_token=new_token(),
        created_at=now,
        last_seen=now,
        expires_at=now + timedelta(hours=settings.session_max_hours),
    )
    db.add(row)
    db.commit()
    return token, row


def load_session(
    db: Session, token: str | None, settings: WebSettings, now: datetime | None = None
) -> CurrentUser | None:
    """The logged-in user for a cookie token, or None (missing, unknown or expired)."""
    if not token:
        return None
    row = db.scalar(select(WebSession).where(WebSession.token_hash == hash_token(token)))
    if row is None:
        return None
    now = now or utcnow()
    idle_limit = row.last_seen + timedelta(minutes=settings.session_idle_minutes)
    if now >= row.expires_at or now >= idle_limit:
        db.delete(row)
        db.commit()
        return None
    if now - row.last_seen >= _TOUCH_EVERY:
        row.last_seen = now
        db.commit()
    user = db.get(User, row.user_id)
    if user is None:
        return None
    return CurrentUser(
        user_id=user.id, username=user.username, session_id=row.id, csrf_token=row.csrf_token
    )


def end_session(db: Session, token: str | None) -> None:
    """Logout: delete the session row (the cookie stops working immediately)."""
    if token:
        db.execute(delete(WebSession).where(WebSession.token_hash == hash_token(token)))
        db.commit()


def _delete_expired(db: Session, settings: WebSettings, now: datetime) -> None:
    idle_cutoff = now - timedelta(minutes=settings.session_idle_minutes)
    db.execute(
        delete(WebSession).where(
            (WebSession.expires_at <= now) | (WebSession.last_seen <= idle_cutoff)
        )
    )
