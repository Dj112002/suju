"""Forgotten password: a one-time reset code that only the owner of this computer can read.

SuJu is local, so by default "Forgot password?" doesn't need email (if you set up
your Gmail in Settings, the same code can also be emailed: app/auth/mailer.py):

  1. Login page -> "Forgot password?" -> "Make a reset code".
  2. The server writes a random code to ~/.suju/reset_code (mode 600: only your macOS
     user can read it) and keeps only a hash of it in memory.
  3. You open that file (Finder, or `cat ~/.suju/reset_code` in Terminal), type the
     code and a new password. Every session is logged out.

Anyone who can read your home folder could also read the SuJu database itself, so
this is as strong as the login it protects. The code expires after a few minutes,
works once, and is thrown away after 5 wrong tries. A new code replaces the old one.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app.db.models import utcnow

MAX_TRIES = 5
# No look-alike characters (0/O, 1/I/L), so it is easy to type.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


@dataclass
class PendingReset:
    code_hash: str
    expires_at: datetime
    tries_left: int = MAX_TRIES


def _hash(code: str) -> str:
    return hashlib.sha256(normalize(code).encode()).hexdigest()


def normalize(code: str) -> str:
    """What the user typed -> canonical form (spaces, dashes and case don't matter)."""
    return "".join(ch for ch in code.upper() if ch.isalnum())


def new_code() -> str:
    """Like 'K7QP-3MZX-W9RT' (12 random characters, about 59 bits)."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def start_reset(minutes: float, now: datetime | None = None) -> tuple[str, PendingReset]:
    """A fresh code (to show / send once) and what the server remembers (only its hash)."""
    now = now or utcnow()
    code = new_code()
    return code, PendingReset(code_hash=_hash(code), expires_at=now + timedelta(minutes=minutes))


def issue_code(path: Path, minutes: float, now: datetime | None = None) -> PendingReset:
    """Write a fresh code to `path` (mode 600) and return what the server remembers."""
    code, pending = start_reset(minutes, now)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise RuntimeError(f"{path} must be a normal file")
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(
            f"{code}\n\nSuJu password reset code. Type it on the reset page within "
            f"{minutes:g} minutes. It works once. Delete this file if you didn't ask for it.\n"
        )
    return pending


def check_code(
    pending: PendingReset | None, typed: str, now: datetime | None = None
) -> tuple[bool, PendingReset | None]:
    """(is the code right?, what to remember next). A used, expired or over-tried code is gone."""
    now = now or utcnow()
    if pending is None or now >= pending.expires_at:
        return False, None
    if hmac.compare_digest(_hash(typed), pending.code_hash):
        return True, None  # works once
    pending.tries_left -= 1
    return False, pending if pending.tries_left > 0 else None


def remove_code_file(path: Path) -> None:
    path.unlink(missing_ok=True)
