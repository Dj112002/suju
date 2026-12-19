"""Start the SuJu web server (dashboard + API) on 127.0.0.1.

Run from the backend/ folder:
    .venv/bin/python -m app.server                # http://127.0.0.1:8765
    .venv/bin/python -m app.server --port 9000
    .venv/bin/python -m app.server --no-watch     # don't follow Claude Code logs
    .venv/bin/python -m app.server --reload       # restart when code changes (development)

Stop it with Ctrl+C. It is like `flask run`, but the server is uvicorn (an ASGI server,
which FastAPI needs for async features such as the live stream).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

import uvicorn

from app.web_settings import get_web_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.server", description="SuJu web server")
    parser.add_argument("--port", type=int, help="port (default 8765, or SUJU_PORT)")
    parser.add_argument(
        "--no-watch", action="store_true", help="don't import/follow Claude Code logs"
    )
    parser.add_argument("--reload", action="store_true", help="auto-restart on code changes")
    args = parser.parse_args(argv)

    # Settings are read from the environment, so pass the flags on that way (this also
    # reaches the worker process that --reload starts).
    if args.port:
        os.environ["SUJU_PORT"] = str(args.port)
    if args.no_watch:
        os.environ["SUJU_WATCH_CLAUDE_CODE"] = "false"
    get_web_settings.cache_clear()
    web = get_web_settings()  # refuses any host that isn't a loopback address

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    print(f"SuJu dashboard: http://{web.host}:{web.port}   (Ctrl+C to stop)")
    uvicorn.run(
        "app.main:app",
        host=web.host,  # 127.0.0.1 only: other computers can't connect
        port=web.port,
        reload=args.reload,
        proxy_headers=False,  # we're not behind a proxy; don't trust X-Forwarded-* headers
        server_header=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
