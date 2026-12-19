"""Settings for the web server (Phase 2). Paths (database, prices) stay in app/config.py.

Same rules as app/config.py: environment variables starting with SUJU_, then
`backend/.env`, then the defaults below. Example: SUJU_PORT=9000.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import BACKEND_DIR


class WebSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUJU_",
        env_file=BACKEND_DIR / ".env",
        extra="ignore",
    )

    # Where the server listens. Must be a loopback address (Architecture.md section 7):
    # nobody else on your Wi-Fi can reach the dashboard.
    host: str = "127.0.0.1"
    port: int = 8765

    # Host names the browser may use to reach us. Anything else is rejected, which
    # blocks "DNS rebinding" (a web page pretending to be localhost).
    allowed_hosts: list[str] = ["127.0.0.1", "localhost"]

    # Login sessions: logged out after this long without using the dashboard...
    session_idle_minutes: int = 12 * 60
    # ...and in any case after this long.
    session_max_hours: int = 7 * 24

    # Run the Claude Code log watcher inside the server (so the dashboard is live).
    # Turn off if you prefer running `python -m app.cli watch` yourself.
    watch_claude_code: bool = True

    # Live stream (/api/stream): how often to look for new usage rows, and an optional
    # limit on how long one connection stays open (the browser reconnects by itself).
    stream_poll_seconds: float = 2.0
    stream_max_seconds: float | None = 30 * 60

    # The desktop pet's read-only token (app/auth/pet_token.py), made on start, mode 600.
    pet_token_file: Path = Path.home() / ".suju" / "pet_token"
    # "Forgot password?": a one-time reset code is written here (mode 600, app/auth/reset.py).
    reset_code_file: Path = Path.home() / ".suju" / "reset_code"
    reset_code_minutes: float = 10.0
    # ...or emailed through your own Gmail (app/auth/mailer.py). One email per minute at most.
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    reset_email_gap_seconds: float = 60.0

    # Mood thresholds (Architecture.md section 4.3) and pet defaults.
    pet_file: Path = BACKEND_DIR / "config" / "pet.yaml"
    coats_file: Path = BACKEND_DIR / "config" / "coats.yaml"

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value == "localhost":
            return value
        try:
            ip = ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("SUJU_HOST must be 127.0.0.1, ::1 or localhost") from exc
        if not ip.is_loopback:
            raise ValueError("SUJU_HOST must be a loopback address (127.0.0.1); see section 7")
        return value

    @field_validator("pet_file", "coats_file", "pet_token_file", "reset_code_file", mode="after")
    @classmethod
    def _expand_user(cls, value: Path) -> Path:
        return value.expanduser()


@lru_cache
def get_web_settings() -> WebSettings:
    return WebSettings()
