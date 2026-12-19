"""The local proxy: an ASGI app (Starlette) that forwards calls and records their usage.

    your script --> http://127.0.0.1:8766/anthropic/v1/messages --> https://api.anthropic.com/v1/messages
                --> http://127.0.0.1:8766/openai/v1/responses   --> https://api.openai.com/v1/responses

The first part of the path picks the provider; the rest is sent to the real API as-is.

What is forwarded
  * method, path, query string and body: unchanged. (One opt-out-able exception: a
    STREAMED OpenAI chat request without stream_options.include_usage gets it added,
    and the extra usage chunk is removed from the reply. See ProxySettings.)
  * request headers: unchanged, INCLUDING your API key (x-api-key / Authorization),
    except hop-by-hop headers (Connection, Transfer-Encoding, ...), Host and
    Content-Length (httpx sets those for the real server), and Accept-Encoding, which
    is set to "identity" so the reply is uncompressed and its usage readable.
  * the reply: status, headers and body bytes unchanged, streamed chunk by chunk as
    they arrive (Server-Sent Events are never buffered). Errors from the real API
    (401, 429, 529, ...) are passed through exactly like any other reply.

What is never stored or logged: API keys or any other header, prompt or response text,
query strings. The log shows method, provider, path, status, model, token counts, cost.

The usage is read by app/collectors/proxy.py and saved as one `usage_events` row per
call (source="proxy") after the reply has been fully sent, so recording never slows
your script down.
"""

from __future__ import annotations

import json
import logging
import time
import zlib
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import anyio
import httpx
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.collectors.proxy import OpenAIReader, UsageReader, reader_for, save_calls
from app.config import get_settings
from app.cost.prices import PriceBook, load_price_book
from app.cost.service import sync_prices_table
from app.db.session import init_db, make_engine, make_session_factory
from app.proxy.settings import ProxySettings, get_proxy_settings
from app.proxy.sse import RawEvent, SSEParser, make_decoder

log = logging.getLogger("suju.proxy")

# Headers that only describe ONE network hop and must not be copied to the next one
# (RFC 9110 section 7.6.1), plus ones httpx / uvicorn set themselves.
_HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
_REQUEST_DROP = _HOP_BY_HOP | {"host", "content-length", "accept-encoding"}
_RESPONSE_DROP = _HOP_BY_HOP

# A JSON reply bigger than this is forwarded but not parsed for usage.
MAX_JSON_BYTES = 64 * 1024 * 1024

_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


# ---------------------------------------------------------------------------
# Header and body helpers
# ---------------------------------------------------------------------------


def _connection_listed(raw_headers: list[tuple[bytes, bytes]]) -> set[str]:
    """Extra hop-by-hop headers named in a `Connection: x, y` header."""
    names: set[str] = set()
    for key, value in raw_headers:
        if key.lower() == b"connection":
            names |= {v.strip().lower() for v in value.decode("latin-1").split(",")}
    return names


def forward_request_headers(raw_headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """The client's headers for the real API (API key included, untouched)."""
    drop = _REQUEST_DROP | _connection_listed(raw_headers)
    headers = [(k, v) for k, v in raw_headers if k.decode("latin-1").lower() not in drop]
    headers.append((b"accept-encoding", b"identity"))  # uncompressed reply: usage readable
    return headers


def forward_response_headers(
    raw_headers: list[tuple[bytes, bytes]], body_changed: bool
) -> list[tuple[bytes, bytes]]:
    """The real API's reply headers for the client (duplicates such as set-cookie kept)."""
    drop = _RESPONSE_DROP | _connection_listed(raw_headers)
    if body_changed:
        drop = drop | {"content-length"}
    return [(k, v) for k, v in raw_headers if k.decode("latin-1").lower() not in drop]


def add_stream_usage_option(body: bytes) -> tuple[bytes, bool]:
    """For a streamed OpenAI chat request, make sure usage is reported at the end.

    Returns (body to send, True if we changed it). Requests that are not streamed, that
    already ask for usage, or whose body isn't a JSON object are left byte-for-byte.
    """
    try:
        payload = json.loads(body)
    except ValueError:
        return body, False
    if not isinstance(payload, dict) or payload.get("stream") is not True:
        return body, False
    options = payload.get("stream_options") or {}
    if not isinstance(options, dict) or options.get("include_usage") is True:
        return body, False
    payload["stream_options"] = {**options, "include_usage": True}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(), True


def _is_usage_only_chunk(event: RawEvent) -> bool:
    """The extra final chat chunk that include_usage adds: `choices: []` plus usage."""
    if not event.parsed or not event.data or event.data.strip() == "[DONE]":
        return False
    try:
        payload = json.loads(event.data)
    except ValueError:
        return False
    return (
        isinstance(payload, dict)
        and payload.get("object") == "chat.completion.chunk"
        and payload.get("choices") == []
        and isinstance(payload.get("usage"), dict)
    )


# ---------------------------------------------------------------------------
# Reading usage while the reply streams past
# ---------------------------------------------------------------------------


class UsageTap:
    """Sits between the real API and the client: forwards bytes, feeds the usage reader.

    Any problem while READING usage (odd JSON, unknown compression, ...) only switches
    usage reading off for that call. It never breaks or changes what the client gets.
    """

    def __init__(
        self,
        reader: UsageReader | None,
        content_type: str,
        content_encoding: str | None,
        strip_usage_chunk: bool,
    ) -> None:
        self.reader = reader
        self.decoder = make_decoder(content_encoding)
        self.mode: str | None = None  # "sse", "json" or None (don't read)
        if reader is not None and self.decoder is not None:
            if "text/event-stream" in content_type:
                self.mode = "sse"
            elif "json" in content_type:
                self.mode = "json"
        elif reader is not None:
            log.warning("cannot read usage: reply is compressed with %r", content_encoding)
        plain = (content_encoding or "identity").strip().lower() in ("", "identity")
        # Removing the usage chunk needs whole events, so only for plain SSE replies.
        self.strip = strip_usage_chunk and self.mode == "sse" and plain
        self.parser = SSEParser()
        self.json_buf = bytearray()

    def _disable(self, why: str) -> None:
        log.warning("usage reading switched off for this call: %s", why)
        self.mode = None

    def _read_events(self, events: list[RawEvent]) -> None:
        if self.mode != "sse" or self.reader is None:
            return
        try:
            for ev in events:
                if ev.parsed and ev.data:
                    self.reader.feed_event(ev.event, ev.data)
        except Exception as exc:  # never let a reader bug break the stream
            self._disable(type(exc).__name__)

    def feed(self, chunk: bytes) -> bytes:
        """Take one raw chunk from the real API; return the bytes to send to the client."""
        if self.strip:
            # Forward whole events (minus the usage-only chunk). This keeps going even if
            # usage reading was switched off, because the parser holds unsent bytes.
            events = self.parser.feed(chunk)  # plain (uncompressed) SSE only
            self._read_events(events)
            return b"".join(ev.raw for ev in events if not _is_usage_only_chunk(ev))
        if self.mode is None:
            return chunk
        try:
            data = self.decoder(chunk)  # type: ignore[misc]
        except zlib.error as exc:
            self._disable(type(exc).__name__)
            return chunk
        if self.mode == "json":
            if len(self.json_buf) + len(data) > MAX_JSON_BYTES:
                self._disable("JSON reply too large")
                self.json_buf.clear()
            else:
                self.json_buf += data
            return chunk
        self._read_events(self.parser.feed(data))
        return chunk

    def flush(self) -> bytes:
        """The stream ended: read what's left; return any bytes still to send."""
        if self.mode == "json" and self.reader is not None:
            try:
                self.reader.feed_json(json.loads(self.json_buf))
            except Exception as exc:
                self._disable(type(exc).__name__)
            return b""
        if self.mode == "sse" or self.strip:
            last = self.parser.flush()
            if last is not None:
                self._read_events([last])
                if self.strip and not _is_usage_only_chunk(last):
                    return last.raw
        return b""


# ---------------------------------------------------------------------------
# The streamed reply
# ---------------------------------------------------------------------------


class ProxiedResponse:
    """An ASGI reply that streams the real API's response to the client chunk by chunk.

    Starlette calls `await response(scope, receive, send)`. We send the status and
    headers, then every chunk the moment it arrives. When the reply is done (or the
    client hangs up), the upstream connection is closed and the usage is recorded.
    """

    def __init__(
        self,
        upstream: httpx.Response,
        tap: UsageTap,
        on_done: Callable[[UsageTap, bool], Awaitable[None]],
    ) -> None:
        self.upstream = upstream
        self.tap = tap
        self.on_done = on_done
        self.headers = forward_response_headers(upstream.headers.raw, body_changed=tap.strip)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        finished = False
        try:
            await send(
                {
                    "type": "http.response.start",
                    "status": self.upstream.status_code,
                    "headers": self.headers,
                }
            )
            async for chunk in self.upstream.aiter_raw():
                out = self.tap.feed(chunk)
                if out:
                    await send({"type": "http.response.body", "body": out, "more_body": True})
            tail = self.tap.flush()
            await send({"type": "http.response.body", "body": tail, "more_body": False})
            finished = True
        finally:
            # Runs even if the client disconnected or the upstream broke mid-stream.
            # Shielded, so a cancelled request still closes the connection and records
            # what was used (tokens are billed even if you stopped reading).
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()
                await self.on_done(self.tap, finished)


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------


def _proxy_error(status: int, message: str) -> JSONResponse:
    """An error made by the PROXY itself (not the real API), in the shape both
    providers' SDKs understand ({"error": {"type", "message"}})."""
    return JSONResponse(
        {"type": "error", "error": {"type": "suju_proxy_error", "message": message}},
        status_code=status,
    )


def open_storage() -> tuple[PriceBook, object]:
    """Load prices and open the SuJu database (same files as `python -m app.cli`)."""
    settings = get_settings()
    claude_dir = Path.home() / ".claude"
    for forbidden in (claude_dir, settings.claude_projects_dir):
        try:
            settings.db_path.resolve().relative_to(forbidden.resolve())
        except ValueError:
            continue
        raise SystemExit(f"Refusing to put the database inside {forbidden}. Change SUJU_DB_PATH.")
    book = load_price_book(settings.prices_file)
    engine = make_engine(settings.db_path)
    init_db(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        sync_prices_table(db, book)
    return book, session_factory


def create_app(
    settings: ProxySettings | None = None,
    *,
    session_factory=None,
    book: PriceBook | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Starlette:
    """Build the proxy app.

    Tests pass their own `session_factory`, `book` and a fake `transport`
    (httpx.MockTransport), so no real API is ever called.
    """
    settings = settings or get_proxy_settings()
    # httpx logs every request URL at INFO level, query string included. Keep it quiet
    # so nothing about your requests ends up in the log except our own summary line.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if session_factory is None or book is None:
        book, session_factory = open_storage()

    client = httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,  # pass redirects to the client, like any reply
        timeout=httpx.Timeout(
            connect=settings.connect_timeout,
            read=settings.read_timeout,
            write=60.0,
            pool=settings.connect_timeout,
        ),
    )
    stats = {"calls_saved": 0, "started_at": datetime.now(UTC).isoformat(timespec="seconds")}

    async def record(tap: UsageTap, finished: bool, label: str) -> None:
        """Save the usage of one call (in a worker thread: the database is synchronous)."""
        reader = tap.reader
        if reader is None:
            return
        try:
            calls = reader.results()
        except Exception as exc:
            log.warning("%s: could not read usage (%s)", label, type(exc).__name__)
            return
        if not calls:
            if isinstance(reader, OpenAIReader) and reader.saw_stream and not finished:
                log.warning("%s: stream ended early, OpenAI sent no usage: NOT recorded", label)
            elif tap.mode is not None:
                log.warning("%s: no usage found in the reply: NOT recorded", label)
            return
        if not finished:
            for call in calls:
                call.complete = False
        try:
            added = await anyio.to_thread.run_sync(save_calls, session_factory, book, calls)
        except Exception as exc:  # e.g. database locked: log, never crash the proxy
            log.error("%s: could not save usage (%s)", label, type(exc).__name__)
            return
        stats["calls_saved"] += len(added)
        for event in added:
            cost = "unknown" if event.cost_usd is None else f"${event.cost_usd:.6f}"
            log.info(
                "%s %s %s in=%d out=%d cache_w=%d cache_r=%d cost=%s%s",
                event.provider,
                event.model,
                event.message_id,
                event.input_tokens,
                event.output_tokens,
                event.cache_write_5m + event.cache_write_1h,
                event.cache_read,
                cost,
                "" if finished else " (stream cut short: numbers are a lower bound)",
            )

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "service": "suju-proxy", **stats})

    async def proxy(request: Request) -> object:
        provider = request.path_params["provider"]
        path = request.path_params["path"]
        base = settings.upstreams.get(provider)
        if base is None:
            return _proxy_error(404, "Unknown provider. Use /anthropic/... or /openai/...")

        # Use the RAW (still %-encoded) path, so it reaches the real API exactly as sent.
        raw_path = request.scope.get("raw_path", b"").decode("latin-1")
        prefix = f"/{provider}"
        rest = raw_path[len(prefix) :] if raw_path.startswith(prefix) else f"/{path}"
        url = httpx.URL(base + rest)
        if url.host != httpx.URL(base).host:  # paranoia: never send a key elsewhere
            return _proxy_error(400, "Bad path.")
        query = request.scope.get("query_string", b"")
        if query:
            url = url.copy_with(query=query)

        body = await request.body()
        reader = reader_for(provider, request.method, path)
        strip = False
        if isinstance(reader, OpenAIReader) and reader.endpoint == "chat":
            if settings.openai_stream_usage:
                body, strip = add_stream_usage_option(body)

        label = f"{request.method} /{provider}/{path}"
        started = time.monotonic()
        upstream_request = client.build_request(
            request.method,
            url,
            headers=forward_request_headers(request.headers.raw),
            content=body,
        )
        try:
            upstream = await client.send(upstream_request, stream=True)
        except httpx.TimeoutException:
            log.warning("%s -> timed out reaching %s", label, url.host)
            return _proxy_error(504, f"SuJu proxy: timed out reaching {url.host}.")
        except httpx.HTTPError as exc:
            # Only the exception TYPE is logged: its text could include request details.
            log.warning("%s -> cannot reach %s (%s)", label, url.host, type(exc).__name__)
            return _proxy_error(502, f"SuJu proxy: cannot reach {url.host}.")

        log.info("%s -> %d (%.2fs)", label, upstream.status_code, time.monotonic() - started)
        # Only successful replies carry billed usage; errors pass through untouched.
        tap = UsageTap(
            reader if upstream.status_code == 200 else None,
            upstream.headers.get("content-type", ""),
            upstream.headers.get("content-encoding"),
            strip_usage_chunk=strip,
        )

        async def on_done(tap: UsageTap, finished: bool) -> None:
            await record(tap, finished, label)

        return ProxiedResponse(upstream, tap, on_done)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        yield
        await client.aclose()

    app = Starlette(
        routes=[
            Route("/_suju/health", health, methods=["GET"]),
            Route("/{provider}/{path:path}", proxy, methods=_ALL_METHODS),
        ],
        middleware=[
            # Only accept requests addressed to this computer (blocks "DNS rebinding":
            # a web page pretending to be localhost).
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
        ],
        lifespan=lifespan,
    )
    app.state.client = client
    app.state.stats = stats
    return app
