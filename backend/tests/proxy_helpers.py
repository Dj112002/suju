"""Shared helpers for the proxy tests (Phase 5).

Everything here is fake: upstream APIs are httpx.MockTransport handlers and the
"API keys" are obviously made-up strings. No test ever talks to Anthropic or OpenAI.
"""

from __future__ import annotations

import json

import httpx
from sqlalchemy import select

from app.db.models import UsageEvent
from app.proxy.app import create_app
from app.proxy.settings import ProxySettings

FAKE_ANTHROPIC_KEY = "sk-ant-FAKE-test-key-0000-never-real"
FAKE_OPENAI_KEY = "sk-FAKE-openai-test-key-1111-never-real"


def make_settings(**overrides) -> ProxySettings:
    # _env_file=None: ignore any real backend/.env during tests.
    return ProxySettings(_env_file=None, **overrides)


class FakeUpstream:
    """Records every request it receives and answers with `handler(request)`."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(await request.aread())
        return await self.handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def build_app(upstream: FakeUpstream, session_factory, book, **settings):
    return create_app(
        make_settings(**settings),
        session_factory=session_factory,
        book=book,
        transport=upstream.transport,
    )


def client_for(app) -> httpx.AsyncClient:
    """An httpx client that calls the proxy app in-process (no network)."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


def sse(event: str | None, data: dict | str) -> bytes:
    """One server-sent event, the way both providers send it."""
    body = data if isinstance(data, str) else json.dumps(data)
    head = f"event: {event}\n" if event else ""
    return f"{head}data: {body}\n\n".encode()


def events(session_factory) -> list[UsageEvent]:
    with session_factory() as db:
        return list(db.scalars(select(UsageEvent).order_by(UsageEvent.id)))


# --- canned provider replies (shapes from the official API references) -----------------

ANTHROPIC_MESSAGE = {
    "id": "msg_01TESTnonstream",
    "type": "message",
    "role": "assistant",
    "model": "claude-opus-5-5",
    "content": [{"type": "text", "text": "SECRET-RESPONSE-TEXT"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {
        "input_tokens": 1000,
        "output_tokens": 500,
        "output_tokens_details": {"thinking_tokens": 200},
        "cache_creation_input_tokens": 3000,
        "cache_creation": {"ephemeral_5m_input_tokens": 2000, "ephemeral_1h_input_tokens": 1000},
        "cache_read_input_tokens": 10000,
        "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 0},
        "service_tier": "standard",
        "speed": "standard",
        "inference_geo": "global",
    },
}


def anthropic_stream(message_id: str = "msg_01TESTstream") -> list[bytes]:
    """A streamed reply split into the chunks the fake server will send."""
    return [
        sse(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "content": [],
                    "model": "claude-sonnet-5-5",
                    "stop_reason": None,
                    "usage": {
                        "input_tokens": 2679,
                        "cache_creation_input_tokens": 100,
                        "cache_creation": {
                            "ephemeral_5m_input_tokens": 100,
                            "ephemeral_1h_input_tokens": 0,
                        },
                        "cache_read_input_tokens": 0,
                        "output_tokens": 3,
                        "speed": "standard",
                        "inference_geo": "us",
                    },
                },
            },
        ),
        sse(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        sse("ping", {"type": "ping"}),
        sse(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "SECRET-RESPONSE-TEXT"},
            },
        ),
        sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
        # Cumulative totals: input grew (web search results were added to the prompt).
        sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {
                    "input_tokens": 10682,
                    "cache_creation_input_tokens": 100,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 510,
                    "server_tool_use": {"web_search_requests": 1},
                },
            },
        ),
        sse("message_stop", {"type": "message_stop"}),
    ]


def openai_chat_stream(with_usage_chunk: bool = True) -> list[bytes]:
    base = {
        "id": "chatcmpl-TESTstream",
        "object": "chat.completion.chunk",
        "created": 1765500000,
        "model": "gpt-4o-mini-2024-07-18",
        "service_tier": "default",
    }
    chunks = [
        sse(None, {**base, "choices": [{"index": 0, "delta": {"role": "assistant"}}]}),
        sse(None, {**base, "choices": [{"index": 0, "delta": {"content": "SECRET"}}]}),
        sse(None, {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
    ]
    if with_usage_chunk:
        usage = {
            "prompt_tokens": 2000,
            "completion_tokens": 300,
            "total_tokens": 2300,
            "prompt_tokens_details": {"cached_tokens": 1024, "cache_write_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": 0},
        }
        chunks.append(sse(None, {**base, "choices": [], "usage": usage}))
    chunks.append(sse(None, "[DONE]"))
    return chunks


OPENAI_RESPONSE = {
    "id": "resp_TEST123",
    "object": "response",
    "status": "completed",
    "model": "gpt-6.3-astra",
    "service_tier": "priority",
    "output": [
        {"type": "web_search_call", "id": "ws_1", "status": "completed"},
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "SECRET-RESPONSE-TEXT"}],
        },
    ],
    "usage": {
        "input_tokens": 12000,
        "input_tokens_details": {
            "cached_tokens": 4000,
            "cache_write_tokens": 7000,
            "cache_write_tokens_details": {"ttl_30m_tokens": 3000, "ttl_12h_tokens": 4000},
        },
        "output_tokens": 900,
        "output_tokens_details": {"reasoning_tokens": 600},
        "total_tokens": 12900,
    },
    "tool_usage": {"web_search": {"num_requests": 1}},
}
