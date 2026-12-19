"""Provider admin keys, kept in the OS Keychain (Architecture.md sections 7 and 8).

The reconciler needs an ADMIN key for each provider (a normal API key is rejected by
the usage/cost endpoints). We store it with `keyring`, which uses:
    macOS   -> Keychain           (look for service "suju" in Keychain Access)
    Windows -> Credential Manager
    Linux   -> Secret Service / KWallet

Keys are never written to files, environment variables, logs or the database.
Add one with:
    .venv/bin/python -m app.reconcile set-key anthropic
"""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

# One Keychain "service" for all of SuJu; the "username" says which key it is.
KEYRING_SERVICE = "suju"

PROVIDERS = ("anthropic", "openai")

# What kind of key each provider needs, in plain words (shown in messages).
KEY_HELP = {
    "anthropic": (
        "an Anthropic Admin API key (starts with 'sk-ant-admin'). Create one in the Claude "
        "Console: Settings -> Admin keys (organization admins only; individual accounts "
        "must first set up an organization)."
    ),
    "openai": (
        "an OpenAI Admin key (starts with 'sk-admin'). Create one at "
        "platform.openai.com -> Settings -> Organization -> Admin keys (organization "
        "owners only)."
    ),
}

# Expected key prefixes, used only for a friendly warning (we still store the key).
KEY_PREFIX = {"anthropic": "sk-ant-admin", "openai": "sk-admin"}


class MissingKeyError(Exception):
    """No admin key stored for this provider. The message tells the user what to do."""

    def __init__(self, provider: str):
        self.provider = provider
        super().__init__(
            f"No {provider} admin key is stored yet, so SuJu can't fetch {provider}'s "
            f"official numbers. You need {KEY_HELP[provider]}\n"
            f"Then run:  .venv/bin/python -m app.reconcile set-key {provider}"
        )


class KeychainUnavailableError(Exception):
    """The OS Keychain could not be used (e.g. no keyring backend on this machine)."""


def _username(provider: str) -> str:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}; use one of {', '.join(PROVIDERS)}")
    return f"{provider}-admin-key"


def get_admin_key(provider: str) -> str | None:
    """The stored admin key, or None if there isn't one."""
    try:
        value = keyring.get_password(KEYRING_SERVICE, _username(provider))
    except KeyringError as exc:
        raise KeychainUnavailableError(f"Could not read the OS Keychain: {exc}") from None
    return value or None


def require_admin_key(provider: str) -> str:
    """The stored admin key; raises MissingKeyError (friendly message) if there isn't one."""
    key = get_admin_key(provider)
    if not key:
        raise MissingKeyError(provider)
    return key


def has_admin_key(provider: str) -> bool:
    try:
        return get_admin_key(provider) is not None
    except KeychainUnavailableError:
        return False


def set_admin_key(provider: str, key: str) -> None:
    key = key.strip()
    if not key:
        raise ValueError("empty key")
    try:
        keyring.set_password(KEYRING_SERVICE, _username(provider), key)
    except KeyringError as exc:
        raise KeychainUnavailableError(f"Could not write to the OS Keychain: {exc}") from None


def delete_admin_key(provider: str) -> bool:
    """Remove the stored key. Returns False if there was none."""
    try:
        keyring.delete_password(KEYRING_SERVICE, _username(provider))
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise KeychainUnavailableError(f"Could not use the OS Keychain: {exc}") from None
    return True


def looks_like_admin_key(provider: str, key: str) -> bool:
    """Light check of the prefix, only used to warn (never shows the key itself)."""
    return key.strip().startswith(KEY_PREFIX[provider])
