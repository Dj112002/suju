"""Run the proxy:  .venv/bin/python -m app.proxy   (Ctrl+C stops it)

Port: SUJU_PROXY_PORT (default 8766). Always listens on 127.0.0.1 only.
"""

from __future__ import annotations

import logging

import uvicorn

from app.proxy.app import create_app
from app.proxy.settings import get_proxy_settings


def main() -> None:
    settings = get_proxy_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app(settings)
    base = f"http://{settings.host}:{settings.port}"
    print("SuJu proxy: point your scripts at", flush=True)
    print(f"  Anthropic: ANTHROPIC_BASE_URL={base}/anthropic", flush=True)
    print(f"  OpenAI:    OPENAI_BASE_URL={base}/openai/v1", flush=True)
    print("Your API keys pass straight through and are never stored. Ctrl+C stops.", flush=True)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level="warning",  # our own log lines (suju.proxy) say what happened
        access_log=False,
        # Pass the real API's Server / Date headers through instead of adding our own.
        server_header=False,
        date_header=False,
    )


if __name__ == "__main__":
    main()
