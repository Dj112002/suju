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
import signal
import sys
import threading
from collections.abc import Callable

import uvicorn

from app.web_settings import get_web_settings

PARENT_CHECK_SECONDS = 2.0


def exit_with_parent(
    get_ppid: Callable[[], int] = os.getppid,
    stop: Callable[[], None] = lambda: os.kill(os.getpid(), signal.SIGTERM),
    every: float = PARENT_CHECK_SECONDS,
    done: threading.Event | None = None,
) -> threading.Thread:
    """Stop the server when the program that started it is gone (the SuJu app).

    When a parent process dies (Force Quit, crash), macOS hands its children to
    launchd, so our parent id changes. Then we send ourselves SIGTERM, which uvicorn
    handles as a normal shutdown. Turned on by SUJU_EXIT_WITH_PARENT=1 (the desktop app).
    """
    parent = get_ppid()
    done = done or threading.Event()

    def watch() -> None:
        while not done.wait(every):
            if get_ppid() != parent:
                logging.getLogger(__name__).info("SuJu app is gone; stopping the server")
                stop()
                return

    thread = threading.Thread(target=watch, name="exit-with-parent", daemon=True)
    thread.start()
    return thread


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
    if os.environ.get("SUJU_EXIT_WITH_PARENT") == "1":
        exit_with_parent()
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
