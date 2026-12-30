"""The SuJu web app (FastAPI): JSON API + browser dashboard. Phase 2.

Run it with `python -m app.server` (see app/server.py and the README).

Flask comparison:
    create_app()        same idea as Flask's application factory
    lifespan()          code that runs once at startup / shutdown (like before_first_request
                        + teardown, but in one place): opens the DB, loads prices, starts
                        the Claude Code watcher
    app.include_router  like app.register_blueprint
    app.state           like app.extensions / app.config: things shared by all requests
"""

from __future__ import annotations

import importlib
import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import deps as api_deps
from app.api import (
    routes_credits,
    routes_pages,
    routes_settings,
    routes_stream,
    routes_summary,
)
from app.api.pet_settings import load_presets
from app.api.templating import STATIC_DIR
from app.auth import routes as auth_routes
from app.auth.deps import LoginRequiredError, require_api_user
from app.auth.mailer import send_mail
from app.auth.pet_token import ensure_pet_token
from app.budget.mood import load_mood_rules
from app.collectors.claude_code_watcher import import_all, watch_projects
from app.config import Settings, get_settings
from app.cost.prices import load_price_book
from app.cost.service import sync_prices_table
from app.db import models_web  # noqa: F401  (registers the Phase 2 tables for create_all)
from app.db.session import init_db, make_engine, make_session_factory
from app.web_settings import WebSettings, get_web_settings

logger = logging.getLogger("suju")

# Routers written in other phases. Each module exposes `router = APIRouter(...)`.
# They are mounted if the file exists; a missing one is simply skipped.
#   module name -> (needs dashboard login?, {their dependency name: ours to use instead})
# All of them need the dashboard login. (The proxy itself is a separate server on its own
# port that your scripts call; this router is only its status page on the dashboard.)
OPTIONAL_ROUTERS: dict[str, tuple[bool, dict[str, Callable[..., Any]]]] = {
    "app.api.routes_estimator": (  # Phase 6
        True,
        {"get_estimator_db": api_deps.get_db, "get_estimator_book": api_deps.get_book},
    ),
    "app.api.routes_proxy": (True, {}),  # Phase 5 (status only)
    "app.api.routes_reconcile": (True, {}),  # Phase 7
}

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Content-Security-Policy: the browser may only load scripts/styles/data from this server.
# 'unsafe-eval' is needed by Alpine.js (it turns x-data="..." strings into code);
# 'unsafe-inline' styles are needed by Tailwind's in-browser build (it injects a <style>).
CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    # "same-origin" (not "no-referrer"): with no-referrer browsers send `Origin: null` on
    # form posts, which SameOriginMiddleware would block.
    "referrer-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


# ---------------------------------------------------------------------------
# Middleware (code that wraps every request, like Flask's before/after_request)
# ---------------------------------------------------------------------------


class SecurityHeadersMiddleware:
    """Adds the headers above to every response; API answers are never cached."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                if scope["path"].startswith("/api/"):
                    headers.setdefault("cache-control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


class SameOriginMiddleware:
    """Blocks POST/PUT/PATCH/DELETE that a browser sends from another web site.

    A second line of defence next to the CSRF tokens: browsers add `Origin` and
    `Sec-Fetch-Site` headers that a web page can't fake. Scripts (curl, Python) send
    neither, so they are not affected.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in UNSAFE_METHODS:
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            cross_site = headers.get("sec-fetch-site") == "cross-site"
            wrong_origin = origin is not None and urlsplit(origin).netloc != headers.get("host")
            if cross_site or wrong_origin:
                response = PlainTextResponse("Cross-site request blocked", status_code=403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Startup / shutdown
# ---------------------------------------------------------------------------


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _start_watcher(app: FastAPI) -> tuple[threading.Event, threading.Thread] | None:
    """Run the Claude Code log watcher in a background thread (catch up, then follow)."""
    settings: Settings = app.state.core_settings
    projects_dir = settings.claude_projects_dir
    if not projects_dir.is_dir():
        logger.warning("Claude Code log folder not found (%s); watcher not started", projects_dir)
        return None
    stop = threading.Event()
    factory, book = app.state.session_factory, app.state.book

    def run() -> None:
        try:
            with factory() as db:
                stats = import_all(db, projects_dir, book)
            logger.info("Imported Claude Code logs: %s new message(s)", stats.new_events)
            watch_projects(factory, projects_dir, book, stop_event=stop)
        except Exception:
            logger.exception("Claude Code watcher stopped because of an error")

    thread = threading.Thread(target=run, name="suju-claude-code-watcher", daemon=True)
    thread.start()
    logger.info("Watching %s for new usage", projects_dir)
    return stop, thread


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.core_settings
    web: WebSettings = app.state.web_settings

    # SuJu must never write inside ~/.claude (Claude Code's folder).
    for forbidden in (Path.home() / ".claude", settings.claude_projects_dir):
        if _is_inside(settings.db_path, forbidden):
            raise RuntimeError(f"Refusing to put the database inside {forbidden}")

    book = load_price_book(settings.prices_file)
    engine = make_engine(settings.db_path)
    init_db(engine)  # creates missing tables, including users / web_sessions / settings
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        sync_prices_table(db, book)

    app.state.book = book
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.mood_rules = load_mood_rules(web.pet_file)
    app.state.presets = load_presets(web.coats_file)
    # The desktop pet reads this file and sends it as a bearer token (read-only routes).
    app.state.pet_token = ensure_pet_token(web.pet_token_file)

    watcher = _start_watcher(app) if web.watch_claude_code else None
    try:
        yield  # the app runs here
    finally:
        if watcher is not None:
            stop, thread = watcher
            stop.set()
            thread.join(timeout=6)
        engine.dispose()


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------


def include_optional_routers(app: FastAPI) -> list[str]:
    """Mount the other phases' routers that exist. Returns the names that were mounted."""
    mounted = []
    for name, (needs_login, overrides) in OPTIONAL_ROUTERS.items():
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:  # the file exists but imports something missing
                logger.exception("Could not load %s; skipped", name)
            else:
                logger.info("Optional router %s not present; skipped", name)
            continue
        except Exception:
            logger.exception("Could not load %s; skipped", name)
            continue
        guard = [Depends(require_api_user)] if needs_login else []
        app.include_router(module.router, dependencies=guard)
        for their_name, ours in overrides.items():
            if hasattr(module, their_name):
                app.dependency_overrides[getattr(module, their_name)] = ours
        mounted.append(name)
        logger.info("Mounted optional router %s", name)
    return mounted


def create_app(
    settings: Settings | None = None, web_settings: WebSettings | None = None
) -> FastAPI:
    """Build the app. Tests pass their own settings (temporary database, no watcher)."""
    web = web_settings or get_web_settings()
    app = FastAPI(
        title="SuJu",
        version="0.2.0",
        summary="Local LLM API cost monitor",
        lifespan=lifespan,
        # The interactive /docs and /redoc pages load Swagger/ReDoc from a CDN, which we
        # don't allow (everything stays local). The schema is still at /openapi.json.
        docs_url=None,
        redoc_url=None,
        # Privacy: no request tracing / metrics, even if OpenTelemetry gets configured.
        telemetry={
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
            "auto_configure": False,
        },
    )
    app.state.core_settings = settings or get_settings()
    app.state.web_settings = web
    app.state.optional_routers = []
    app.state.send_mail = send_mail  # password-reset email (tests swap in a fake)

    # Middleware: the LAST one added runs FIRST.
    app.add_middleware(SameOriginMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=web.allowed_hosts)
    app.add_middleware(SecurityHeadersMiddleware)

    @app.exception_handler(LoginRequiredError)
    async def _login_required(_request: Request, exc: LoginRequiredError) -> RedirectResponse:
        return RedirectResponse("/login" if exc.has_account else "/setup", status_code=303)

    app.include_router(auth_routes.api_router)
    app.include_router(auth_routes.page_router)
    app.include_router(routes_summary.public_router)
    app.include_router(routes_summary.router)
    app.include_router(routes_summary.reader_router)
    app.include_router(routes_summary.pet_router)
    app.include_router(routes_credits.router)
    app.include_router(routes_settings.router)
    app.include_router(routes_settings.reader_router)
    app.include_router(routes_stream.router)
    app.include_router(routes_pages.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # Browsers ask for /favicon.ico on their own, whatever the page links to. Public: no login.
    @app.get("/favicon.ico", include_in_schema=False)
    async def _favicon() -> FileResponse:
        return FileResponse(Path(STATIC_DIR) / "favicon" / "favicon.ico", media_type="image/x-icon")

    app.state.optional_routers = include_optional_routers(app)
    return app


app = create_app()
