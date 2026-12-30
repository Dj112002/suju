"""The desktop pet's read-only token (replaces copying the browser login cookie).

On start the backend makes sure ~/.suju/pet_token exists: one random secret, in a file
only you can read (mode 600, folder 700). The pet (desktop/src/main/petToken.ts) reads
the file and sends

    Authorization: Bearer <token>

It is accepted only:
  - on read-only GET routes (/api/summary, /api/stream), never to change data;
  - on POST /api/pet/activity, which only records "the user is at the keyboard now" (a time,
    kept in memory) so the dashboard's mood matches the pet's;
  - from this computer (the client address must be loopback, like the server itself).

Anyone who can read your home folder could also read your SuJu database, so a file
with mode 600 is the right level of protection for a local app.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
import stat
from pathlib import Path

from fastapi import Request

TOKEN_BYTES = 32  # token_urlsafe(32) -> 43 characters
MIN_TOKEN_CHARS = 32  # a shorter file content is treated as broken and replaced


def ensure_pet_token(path: Path) -> str:
    """Return the token in `path`, creating (or repairing) the file first."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError(f"{path} must be a normal file")
    if path.exists():
        os.chmod(path, 0o600)  # tighten it if someone loosened it
        token = path.read_text(encoding="utf-8").strip()
        if len(token) >= MIN_TOKEN_CHARS and token.isascii() and token.isprintable():
            return token
        path.unlink()  # empty or broken: make a new one
    token = secrets.token_urlsafe(TOKEN_BYTES)
    # O_EXCL: never write through a file someone else just created.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token


def file_mode(path: Path) -> int:
    """Permission bits of the file (e.g. 0o600)."""
    return stat.S_IMODE(path.stat().st_mode)


def _bearer(request: Request) -> str | None:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def _from_this_computer(request: Request) -> bool:
    host = request.client.host if request.client else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_pet_request(request: Request) -> bool:
    """True if the request carries the pet token and comes from this computer."""
    expected: str | None = getattr(request.app.state, "pet_token", None)
    given = _bearer(request)
    if not expected or not given or not _from_this_computer(request):
        return False
    return hmac.compare_digest(given.encode(), expected.encode())
