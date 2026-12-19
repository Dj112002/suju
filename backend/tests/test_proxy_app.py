"""The local proxy end to end, with FAKE upstream servers (httpx.MockTransport).

Covers: non-streaming and streaming pass-through (chunks arrive one by one), usage
capture for Anthropic and OpenAI, upstream errors passed through unchanged, and API
keys never being stored or logged.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time

import anyio
import httpx
import pytest
import uvicorn

from tests.proxy_helpers import (
    ANTHROPIC_MESSAGE,
    FAKE_ANTHROPIC_KEY,
    FAKE_OPENAI_KEY,
    OPENAI_RESPONSE,
    FakeUpstream,
    anthropic_stream,
    build_app,
    client_for,
    events,
    openai_chat_stream,
    sse,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def json_reply(body: dict, status: int = 200, **headers) -> httpx.Response:
    """A JSON reply delivered like a real server does: a byte stream with a length."""
    data = json.dumps(body).encode()

    async def stream():
        yield data

    return httpx.Response(
        status,
        content=stream(),
        headers={"content-type": "application/json", "content-length": str(len(data)), **headers},
    )


def stream_reply(chunks, status: int = 200) -> httpx.Response:
    async def body():
        for chunk in chunks:
            yield chunk

    return httpx.Response(
        status, content=body(), headers={"content-type": "text/event-stream; charset=utf-8"}
    )


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


async def test_anthropic_non_streaming_passthrough_and_usage(session_factory, book):
    async def handler(request):
        return json_reply(ANTHROPIC_MESSAGE, **{"request-id": "req_123", "x-custom": "kept"})

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    request_body = b'{"model":"claude-opus-5-5","max_tokens":1024,"messages":[]}'
    async with client_for(app) as client:
        reply = await client.post(
            "/anthropic/v1/messages?beta=true",
            content=request_body,
            headers={
                "x-api-key": FAKE_ANTHROPIC_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )

    # Forwarded unchanged: method, path, query, body, API key and other headers.
    sent = upstream.requests[0]
    assert sent.method == "POST"
    assert str(sent.url) == "https://api.anthropic.com/v1/messages?beta=true"
    assert upstream.bodies[0] == request_body
    assert sent.headers["x-api-key"] == FAKE_ANTHROPIC_KEY
    assert sent.headers["anthropic-version"] == "2023-06-01"
    assert sent.headers["host"] == "api.anthropic.com"
    assert sent.headers["accept-encoding"] == "identity"

    # Returned unchanged.
    assert reply.status_code == 200
    assert reply.json() == ANTHROPIC_MESSAGE
    assert reply.headers["request-id"] == "req_123"
    assert reply.headers["x-custom"] == "kept"

    [event] = events(session_factory)
    assert event.source == "proxy"
    assert event.provider == "anthropic"
    assert event.message_id == "msg_01TESTnonstream"
    assert (event.input_tokens, event.output_tokens, event.thinking_tokens) == (1000, 500, 200)
    assert (event.cache_write_5m, event.cache_write_1h, event.cache_read) == (2000, 1000, 10000)
    assert event.web_search_requests == 2
    assert event.cost_status == "ok"
    # Opus 5.5: 1000x4 + 500x20 + 2000x5 + 1000x8 + 10000x0.2 per MTok + 2 searches x $0.01
    assert event.cost_usd == pytest.approx(0.034 + 0.02)


async def _call_asgi(app, method, path, body, headers, on_body=None):
    """Call the app at the ASGI level, so we can watch each chunk as it is sent."""
    messages = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1:8766"), *headers],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8766),
    }
    sent_request = False

    async def receive():
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": body, "more_body": False}
        await anyio.sleep_forever()

    async def send(message):
        messages.append(message)
        if on_body is not None and message["type"] == "http.response.body":
            await on_body(message)

    await app(scope, receive, send)
    return messages


async def test_anthropic_stream_is_not_buffered_and_usage_is_read(session_factory, book):
    chunks = anthropic_stream()
    first_chunk_reached_client = anyio.Event()

    async def slow_body():
        yield chunks[0]
        # The fake server sends the rest only AFTER the client has the first chunk.
        # A proxy that buffered the whole stream would wait here forever (-> timeout).
        with anyio.fail_after(5):
            await first_chunk_reached_client.wait()
        for chunk in chunks[1:]:
            yield chunk

    async def handler(request):
        return httpx.Response(
            200, content=slow_body(), headers={"content-type": "text/event-stream"}
        )

    async def on_body(message):
        if message["body"]:
            first_chunk_reached_client.set()

    app = build_app(FakeUpstream(handler), session_factory, book)
    messages = await _call_asgi(
        app,
        "POST",
        "/anthropic/v1/messages",
        b'{"stream": true}',
        [(b"x-api-key", FAKE_ANTHROPIC_KEY.encode())],
        on_body,
    )

    start = messages[0]
    assert start["type"] == "http.response.start" and start["status"] == 200
    bodies = [m["body"] for m in messages[1:]]
    assert bodies[0] == chunks[0]  # first chunk forwarded on its own, unchanged
    assert b"".join(bodies) == b"".join(chunks)  # whole stream byte-for-byte

    [event] = events(session_factory)
    assert event.message_id == "msg_01TESTstream"
    assert event.model == "claude-sonnet-5-5"
    # message_delta totals replace message_start's numbers.
    assert (event.input_tokens, event.output_tokens) == (10682, 510)
    assert (event.cache_write_5m, event.cache_write_1h) == (100, 0)
    assert event.web_search_requests == 1
    assert event.inference_geo == "us"
    # Sonnet 5.5 ($2 / $10 / write5m $2.50) x 1.1 for US-only inference, + 1 search.
    assert event.cost_usd == pytest.approx((10682 * 2 + 510 * 10 + 100 * 2.5) / 1e6 * 1.1 + 0.01)


async def test_client_disconnect_mid_stream_still_records_and_closes(session_factory, book):
    chunks = anthropic_stream("msg_01TESTcut")
    replies = []

    async def handler(request):
        reply = stream_reply(chunks)
        replies.append(reply)
        return reply

    async def on_body(message):
        if message["body"]:
            raise OSError("client went away")  # like uvicorn when the client hangs up

    app = build_app(FakeUpstream(handler), session_factory, book)
    with pytest.raises(OSError):
        await _call_asgi(
            app, "POST", "/anthropic/v1/messages", b"{}", [(b"x-api-key", b"k")], on_body
        )

    assert replies[0].is_closed  # upstream connection closed
    [event] = events(session_factory)  # the input tokens are known from message_start
    assert event.message_id == "msg_01TESTcut"
    assert event.input_tokens == 2679


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------


async def test_openai_chat_non_streaming(session_factory, book):
    reply_body = {
        "id": "chatcmpl-TEST1",
        "object": "chat.completion",
        "model": "gpt-4o-mini-2024-07-18",
        "service_tier": "default",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "SECRET"}}],
        "usage": {
            "prompt_tokens": 2000,
            "completion_tokens": 300,
            "total_tokens": 2300,
            "prompt_tokens_details": {"cached_tokens": 1024, "cache_write_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 0},
        },
    }

    async def handler(request):
        return json_reply(reply_body)

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    body = b'{"model":"gpt-4o-mini","messages":[]}'
    async with client_for(app) as client:
        reply = await client.post(
            "/openai/v1/chat/completions",
            content=body,
            headers={"authorization": f"Bearer {FAKE_OPENAI_KEY}"},
        )

    assert str(upstream.requests[0].url) == "https://api.openai.com/v1/chat/completions"
    assert upstream.requests[0].headers["authorization"] == f"Bearer {FAKE_OPENAI_KEY}"
    assert upstream.bodies[0] == body  # not streamed: never modified
    assert reply.json() == reply_body

    [event] = events(session_factory)
    assert event.provider == "openai"
    assert event.model == "gpt-4o-mini-2024-07-18"
    assert (event.input_tokens, event.cache_read, event.output_tokens) == (976, 1024, 300)
    assert event.speed == "standard"
    # gpt-4o-mini: $0.15 in, $0.075 cached, $0.60 out
    assert event.cost_usd == pytest.approx((976 * 0.15 + 1024 * 0.075 + 300 * 0.60) / 1e6)


async def test_openai_chat_stream_gets_usage_added_then_hidden(session_factory, book):
    async def handler(request):
        return stream_reply(openai_chat_stream(with_usage_chunk=True))

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    body = b'{"model": "gpt-4o-mini", "stream": true, "messages": []}'
    async with client_for(app) as client:
        reply = await client.post("/openai/v1/chat/completions", content=body)

    # The proxy asked OpenAI for usage...
    sent = json.loads(upstream.bodies[0])
    assert sent["stream_options"] == {"include_usage": True}
    assert sent["model"] == "gpt-4o-mini" and sent["stream"] is True
    # ...and the client gets exactly the stream it asked for (no usage-only chunk).
    assert reply.content == b"".join(openai_chat_stream(with_usage_chunk=False))
    assert "content-length" not in reply.headers or int(reply.headers["content-length"]) == len(
        reply.content
    )

    [event] = events(session_factory)
    assert event.message_id == "chatcmpl-TESTstream"
    assert (event.input_tokens, event.cache_read, event.output_tokens) == (976, 1024, 300)


async def test_openai_chat_stream_that_asked_for_usage_is_untouched(session_factory, book):
    async def handler(request):
        return stream_reply(openai_chat_stream(with_usage_chunk=True))

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    body = b'{"model":"gpt-4o-mini","stream":true,"stream_options":{"include_usage":true}}'
    async with client_for(app) as client:
        reply = await client.post("/openai/v1/chat/completions", content=body)

    assert upstream.bodies[0] == body
    assert reply.content == b"".join(openai_chat_stream(with_usage_chunk=True))
    assert len(events(session_factory)) == 1


async def test_openai_stream_usage_option_can_be_turned_off(session_factory, book, caplog):
    async def handler(request):
        return stream_reply(openai_chat_stream(with_usage_chunk=False))

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book, openai_stream_usage=False)
    body = b'{"model": "gpt-4o-mini", "stream": true}'
    with caplog.at_level(logging.WARNING, logger="suju.proxy"):
        async with client_for(app) as client:
            reply = await client.post("/openai/v1/chat/completions", content=body)

    assert upstream.bodies[0] == body  # byte-for-byte
    assert reply.content == b"".join(openai_chat_stream(with_usage_chunk=False))
    assert events(session_factory) == []  # OpenAI sent no usage, so nothing to record
    assert "NOT recorded" in caplog.text


async def test_openai_responses_stream_usage(session_factory, book):
    created = {"id": "resp_TEST123", "object": "response", "status": "in_progress", "usage": None}
    chunks = [
        sse("response.created", {"type": "response.created", "response": created}),
        sse(
            "response.output_text.delta",
            {"type": "response.output_text.delta", "delta": "SECRET-RESPONSE-TEXT"},
        ),
        sse("response.completed", {"type": "response.completed", "response": OPENAI_RESPONSE}),
    ]

    async def handler(request):
        return stream_reply(chunks)

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    body = b'{"model":"gpt-6.3-astra","stream":true,"input":"hi"}'
    async with client_for(app) as client:
        reply = await client.post("/openai/v1/responses", content=body)

    assert upstream.bodies[0] == body  # the Responses API always streams usage
    assert reply.content == b"".join(chunks)

    [event] = events(session_factory)
    assert event.message_id == "resp_TEST123"
    assert event.model == "gpt-6.3-astra"
    # input 12000 = 1000 ordinary + 4000 cached + 3000 (30m write) + 4000 (12h write)
    assert (event.input_tokens, event.cache_read) == (1000, 4000)
    assert (event.cache_write_5m, event.cache_write_1h) == (3000, 4000)
    assert (event.output_tokens, event.thinking_tokens) == (900, 600)
    assert event.web_search_requests == 1
    assert event.speed == "fast"  # service_tier "priority" = Fast mode
    # gpt-6.3-astra $8 in / $0.40 cached / $10 30m / $20 12h / $40 out, x2 for Fast,
    # plus one web search at $10 / 1,000.
    tokens = 1000 * 8 + 4000 * 0.4 + 3000 * 10 + 4000 * 20 + 900 * 40
    assert event.cost_usd == pytest.approx(tokens * 2 / 1e6 + 0.01)


# ---------------------------------------------------------------------------
# Errors, dedupe, routing
# ---------------------------------------------------------------------------


async def test_upstream_errors_pass_through_unchanged(session_factory, book):
    error = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}

    async def handler(request):
        return json_reply(error, status=429, **{"retry-after": "7"})

    app = build_app(FakeUpstream(handler), session_factory, book)
    async with client_for(app) as client:
        reply = await client.post("/anthropic/v1/messages", content=b"{}")

    assert reply.status_code == 429
    assert reply.json() == error
    assert reply.headers["retry-after"] == "7"
    assert events(session_factory) == []


async def test_upstream_401_for_openai_passes_through(session_factory, book):
    error = {"error": {"message": "Incorrect API key provided", "type": "invalid_request_error"}}

    async def handler(request):
        return json_reply(error, status=401)

    app = build_app(FakeUpstream(handler), session_factory, book)
    async with client_for(app) as client:
        reply = await client.post("/openai/v1/responses", content=b"{}")
    assert reply.status_code == 401 and reply.json() == error


async def test_unreachable_upstream_gives_a_proxy_error(session_factory, book):
    async def handler(request):
        raise httpx.ConnectError("connection refused")

    app = build_app(FakeUpstream(handler), session_factory, book)
    async with client_for(app) as client:
        reply = await client.post("/anthropic/v1/messages", content=b"{}")
    assert reply.status_code == 502
    assert reply.json()["error"]["type"] == "suju_proxy_error"


async def test_same_message_twice_is_stored_once(session_factory, book):
    async def handler(request):
        return json_reply(ANTHROPIC_MESSAGE)

    app = build_app(FakeUpstream(handler), session_factory, book)
    async with client_for(app) as client:
        for _ in range(2):
            await client.post("/anthropic/v1/messages", content=b"{}")
    assert len(events(session_factory)) == 1


async def test_non_billable_endpoints_and_unknown_provider(session_factory, book):
    async def handler(request):
        return json_reply({"input_tokens": 42})

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    async with client_for(app) as client:
        counted = await client.post("/anthropic/v1/messages/count_tokens", content=b"{}")
        models = await client.get("/openai/v1/models")
        unknown = await client.get("/gemini/v1/models")

    assert counted.json() == {"input_tokens": 42}
    assert models.status_code == 200
    assert str(upstream.requests[1].url) == "https://api.openai.com/v1/models"
    assert unknown.status_code == 404
    assert events(session_factory) == []


async def test_percent_encoded_path_is_forwarded_raw(session_factory, book):
    async def handler(request):
        return json_reply({})

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    async with client_for(app) as client:
        await client.get("/openai/v1/files/file%2Dabc%20x/content")
    assert upstream.requests[0].url.raw_path == b"/v1/files/file%2Dabc%20x/content"


async def test_requests_for_other_host_names_are_refused(session_factory, book):
    async def handler(request):
        return json_reply({})

    upstream = FakeUpstream(handler)
    app = build_app(upstream, session_factory, book)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
    ) as client:
        reply = await client.post("/anthropic/v1/messages", content=b"{}")
    assert reply.status_code == 400
    assert upstream.requests == []


async def test_health(session_factory, book):
    async def handler(request):
        return json_reply(ANTHROPIC_MESSAGE)

    app = build_app(FakeUpstream(handler), session_factory, book)
    async with client_for(app) as client:
        await client.post("/anthropic/v1/messages", content=b"{}")
        health = (await client.get("/_suju/health")).json()
    assert health["ok"] is True and health["service"] == "suju-proxy"
    assert health["calls_saved"] == 1


# ---------------------------------------------------------------------------
# Privacy: keys and text never stored or logged
# ---------------------------------------------------------------------------


async def test_api_keys_and_text_are_never_stored_or_logged(tmp_path, book, caplog):
    from app.db.session import init_db, make_engine, make_session_factory

    db_file = tmp_path / "privacy.db"
    engine = make_engine(db_file)
    init_db(engine)
    session_factory = make_session_factory(engine)

    async def handler(request):
        if request.url.path.endswith("/messages"):
            return stream_reply(anthropic_stream("msg_01PRIVACY"))
        return json_reply(OPENAI_RESPONSE)

    app = build_app(FakeUpstream(handler), session_factory, book)
    with caplog.at_level(logging.DEBUG):  # every logger, every level
        async with client_for(app) as client:
            await client.post(
                "/anthropic/v1/messages",
                content=b'{"messages":[{"role":"user","content":"SECRET-PROMPT-TEXT"}]}',
                headers={"x-api-key": FAKE_ANTHROPIC_KEY},
            )
            await client.post(
                "/openai/v1/responses?token=QUERY-SECRET",
                content=b'{"input":"SECRET-PROMPT-TEXT"}',
                headers={"authorization": f"Bearer {FAKE_OPENAI_KEY}"},
            )

    assert len(events(session_factory)) == 2
    engine.dispose()
    stored = b"".join(p.read_bytes() for p in tmp_path.glob("privacy.db*"))
    logged = caplog.text
    for secret in (FAKE_ANTHROPIC_KEY, FAKE_OPENAI_KEY, "SECRET-PROMPT-TEXT"):
        assert secret.encode() not in stored
        assert secret not in logged
    assert b"SECRET-RESPONSE-TEXT" not in stored
    assert "SECRET-RESPONSE-TEXT" not in logged
    assert "QUERY-SECRET" not in logged


# ---------------------------------------------------------------------------
# A real server on a real socket (uvicorn), still with a fake upstream
# ---------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_real_uvicorn_server_streams_incrementally(session_factory, book):
    chunks = anthropic_stream("msg_01UVICORN")
    gate = threading.Event()  # set by the test once the first chunk arrived

    async def gated_body():
        yield chunks[0]
        for _ in range(500):  # wait up to 5 s for the client to see chunk 1
            if gate.is_set():
                break
            await anyio.sleep(0.01)
        else:
            raise AssertionError("proxy buffered the stream")
        for chunk in chunks[1:]:
            yield chunk

    async def handler(request):
        return httpx.Response(
            200, content=gated_body(), headers={"content-type": "text/event-stream"}
        )

    app = build_app(FakeUpstream(handler), session_factory, book)
    port = _free_port()
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", lifespan="on", access_log=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.02)
        assert server.started

        received = []
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            async with client.stream(
                "POST", "/anthropic/v1/messages", content=b"{}", headers={"x-api-key": "k"}
            ) as reply:
                assert reply.status_code == 200
                async for piece in reply.aiter_raw():
                    received.append(piece)
                    gate.set()
        assert b"".join(received) == b"".join(chunks)
        assert received[0] == chunks[0]
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert [e.message_id for e in events(session_factory)] == ["msg_01UVICORN"]
