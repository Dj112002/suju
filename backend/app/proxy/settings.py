"""Settings for the local proxy (Phase 5). Paths (database, prices) stay in app/config.py.

Same rules as app/config.py: environment variables, then `backend/.env`, then the
defaults below. All names start with SUJU_PROXY_, for example:

    SUJU_PROXY_PORT=8766                      # where your scripts send their requests
    SUJU_PROXY_OPENAI_STREAM_USAGE=false      # see `openai_stream_usage` below
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache

import httpx
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import BACKEND_DIR


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class ProxySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUJU_PROXY_",
        env_file=BACKEND_DIR / ".env",
        extra="ignore",
    )

    # Where the proxy listens. Loopback only (Architecture.md section 7): nothing else
    # on your network can use it. 8766 = next to the dashboard's 8765.
    host: str = "127.0.0.1"
    port: int = 8766

    # Real API servers. Only change these for testing; they must be https (your API key
    # travels to them), except for a loopback address.
    anthropic_upstream: str = "https://api.anthropic.com"
    openai_upstream: str = "https://api.openai.com"

    # OpenAI only reports usage in a STREAMED Chat Completion when the request sets
    # stream_options.include_usage = true. When this is on (default) and a streamed
    # chat request doesn't set it, the proxy adds it, then removes the extra usage-only
    # chunk again, so your script sees the same stream it asked for. Turn off to forward
    # such requests byte-for-byte (their usage is then NOT recorded).
    openai_stream_usage: bool = True

    # Seconds. Long thinking / reasoning calls can take minutes, so reads wait long.
    connect_timeout: float = 10.0
    read_timeout: float = 600.0

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if not _is_loopback(value):
            raise ValueError("SUJU_PROXY_HOST must be a loopback address (127.0.0.1)")
        return value

    @field_validator("anthropic_upstream", "openai_upstream")
    @classmethod
    def _https_upstream(cls, value: str) -> str:
        url = httpx.URL(value)
        if url.scheme == "https" or (url.scheme == "http" and _is_loopback(url.host)):
            return value.rstrip("/")
        raise ValueError("upstream URLs must use https:// (your API key is sent to them)")

    @property
    def upstreams(self) -> dict[str, str]:
        """Provider name in the proxy URL -> real API base URL."""
        return {"anthropic": self.anthropic_upstream, "openai": self.openai_upstream}


@lru_cache
def get_proxy_settings() -> ProxySettings:
    return ProxySettings()
