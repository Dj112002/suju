"""Password hashing with argon2id (argon2-cffi's recommended defaults).

Like werkzeug's generate_password_hash / check_password_hash in Flask, but argon2.
The hash string contains its own salt and settings, so we store only that string.
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()

# Used when the username doesn't exist, so a wrong username takes as long as a wrong
# password (no hint about which usernames exist).
_DUMMY_HASH = _hasher.hash("suju-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True if `password` matches. Pass None for "no such user" (still does the work)."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True if the hash was made with older/weaker settings (re-hash on next login)."""
    return _hasher.check_needs_rehash(password_hash)
