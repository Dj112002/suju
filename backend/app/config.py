"""App settings (paths) for SuJu's backend.

Values come from, in order of priority:
  1. environment variables starting with SUJU_   (e.g. SUJU_DB_PATH=/tmp/test.db)
  2. a `backend/.env` file with the same names    (see .env.example)
  3. the defaults below

This is like Flask's `app.config`, but typed and validated by pydantic-settings.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ folder (this file is backend/app/config.py)
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUJU_",
        env_file=BACKEND_DIR / ".env",
        extra="ignore",
    )

    # SQLite database file. Kept OUTSIDE the repo (it is personal usage data).
    db_path: Path = Path.home() / ".suju" / "suju.db"

    # Where Claude Code writes its session logs. SuJu only ever READS from here.
    claude_projects_dir: Path = Path.home() / ".claude" / "projects"

    # Versioned price table (Architecture.md 3.2).
    prices_file: Path = BACKEND_DIR / "config" / "prices.yaml"

    @field_validator("db_path", "claude_projects_dir", "prices_file", mode="after")
    @classmethod
    def _expand_user(cls, value: Path) -> Path:
        # Allow "~/something" in .env files.
        return value.expanduser()


@lru_cache
def get_settings() -> Settings:
    """Return the settings (created once, then reused)."""
    return Settings()
