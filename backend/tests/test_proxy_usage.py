"""Usage readers, SSE splitting and saving for the proxy (no network at all)."""

from __future__ import annotations

import gzip
import json

import pytest

from app.collectors.proxy import (
    AnthropicReader,
    OpenAIReader,
    openai_speed,
    reader_for,
    save_calls,
)
from app.proxy.app import UsageTap, add_stream_usage_option
from app.proxy.sse import SSEParser, make_decoder
from tests.proxy_helpers import (
    ANTHROPIC_MESSAGE,
    OPENAI_RESPONSE,
    anthropic_stream,
    events,
    openai_chat_stream,
)

# ---------------------------------------------------------------------------
# SSE splitting
# ---------------------------------------------------------------------------


def test_sse_parser_handles_events_split_across_chunks():
    stream = b"".join(anthropic_stream())
    parser = SSEParser()
    seen = []
    for i in range(0, len(stream), 7):  # 7-byte pieces: events cut at random places
        seen += parser.feed(stream[i : i + 7])
    assert parser.flush() is None
    assert [e.event for e in seen] == [
        "message_start",
        "content_block_start",
        "ping",
        "content_block_delta",
        "content_block_stop",
        "message_delta",
        "message_stop",
    ]
    assert b"".join(e.raw for e in seen) == stream  # raw bytes kept exactly


def test_sse_parser_crlf_comments_and_multiline_data():
    parser = SSEParser()
    got = parser.feed(b': keep-alive\r\n\r\nevent: x\r\ndata: {"a":\r\ndata: 1}\r\n\r\n')
    assert got[0].data == ""  # a comment-only event has no data
    assert got[1].event == "x" and json.loads(got[1].data) == {"a": 1}


def test_sse_parser_flush_returns_unterminated_last_event():
    parser = SSEParser()
    assert parser.feed(b"data: [DONE]") == []
    last = parser.flush()
    assert last is not None and last.data == "[DONE]"


def test_decoder_handles_gzip_and_refuses_unknown():
    decode = make_decoder("gzip")
    packed = gzip.compress(b'{"ok": true}')
    assert decode(packed[:5]) + decode(packed[5:]) == b'{"ok": true}'
    assert make_decoder(None)(b"x") == b"x"
    assert make_decoder("br") is None


def test_usage_tap_reads_gzipped_json_but_forwards_raw_bytes():
    reader = AnthropicReader()
    tap = UsageTap(reader, "application/json", "gzip", strip_usage_chunk=False)
    packed = gzip.compress(json.dumps(ANTHROPIC_MESSAGE).encode())
    assert tap.feed(packed) == packed  # the client gets the compressed bytes untouched
    assert tap.flush() == b""
    assert reader.results()[0].input_tokens == 1000


def test_usage_tap_survives_garbage():
    reader = AnthropicReader()
    tap = UsageTap(reader, "application/json", None, strip_usage_chunk=False)
    assert tap.feed(b"not json at all") == b"not json at all"
    assert tap.flush() == b""
    assert reader.results() == []


# ---------------------------------------------------------------------------
# Which endpoints are tracked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "method", "path", "tracked"),
    [
        ("anthropic", "POST", "v1/messages", True),
        ("anthropic", "POST", "v1/messages/", True),
        ("anthropic", "POST", "v1/messages/count_tokens", False),
        ("anthropic", "POST", "v1/messages/batches", False),
        ("anthropic", "GET", "v1/models", False),
        ("openai", "POST", "v1/chat/completions", True),
        ("openai", "POST", "v1/responses", True),
        ("openai", "GET", "v1/responses/resp_123", False),
        ("openai", "POST", "v1/embeddings", False),
    ],
)
def test_reader_for(provider, method, path, tracked):
    assert (reader_for(provider, method, path) is not None) is tracked


# ---------------------------------------------------------------------------
# Anthropic details
# ---------------------------------------------------------------------------


def _feed_stream(reader, chunks):
    parser = SSEParser()
    for chunk in chunks:
        for ev in parser.feed(chunk):
            reader.feed_event(ev.event, ev.data)


def test_anthropic_stream_without_message_stop_is_marked_incomplete():
    reader = AnthropicReader()
    _feed_stream(reader, anthropic_stream()[:3])  # cut off after a ping
    [call] = reader.results()
    assert call.complete is False
    assert call.input_tokens == 2679 and call.output_tokens == 3


def test_anthropic_cache_split_tops_up_when_delta_raises_the_total():
    reader = AnthropicReader()
    reader.feed_event(
        "message_start",
        json.dumps(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "model": "claude-opus-5-5",
                    "usage": {
                        "input_tokens": 5,
                        "cache_creation_input_tokens": 100,
                        "cache_creation": {
                            "ephemeral_5m_input_tokens": 40,
                            "ephemeral_1h_input_tokens": 60,
                        },
                    },
                },
            }
        ),
    )
    reader.feed_event(
        "message_delta",
        json.dumps(
            {
                "type": "message_delta",
                "usage": {"output_tokens": 9, "cache_creation_input_tokens": 150},
            }
        ),
    )
    [call] = reader.results()
    assert (call.cache_write_5m, call.cache_write_1h) == (90, 60)


def test_anthropic_server_side_fallback_bills_each_attempt():
    message = {
        "id": "msg_fb",
        "type": "message",
        "model": "claude-opus-4-8",
        "content": [
            {
                "type": "fallback",
                "to": {"model": "claude-opus-4-8"},
                "trigger": {"type": "refusal", "category": "cyber"},
            },
            {"type": "text", "text": "hi"},
        ],
        "usage": {
            "input_tokens": 412,
            "output_tokens": 264,
            "iterations": [
                {
                    "type": "message",
                    "model": "claude-fable-5",
                    "input_tokens": 535,
                    "output_tokens": 40,  # declined mid-output: billed
                },
                {
                    "type": "fallback_message",
                    "model": "claude-opus-4-8",
                    "input_tokens": 412,
                    "output_tokens": 264,
                },
            ],
        },
    }
    reader = AnthropicReader()
    reader.feed_json(message)
    main, declined = reader.results()
    assert (main.message_id, main.model, main.input_tokens) == ("msg_fb", "claude-opus-4-8", 412)
    assert declined.message_id == "msg_fb#0"
    assert (declined.model, declined.input_tokens, declined.output_tokens) == (
        "claude-fable-5",
        535,
        40,
    )


def test_anthropic_refusal_before_output_billed_only_for_billed_categories():
    def run(category):
        reader = AnthropicReader()
        reader.feed_json(
            {
                "id": "msg_x",
                "type": "message",
                "model": "claude-opus-4-8",
                "content": [{"type": "fallback", "trigger": {"category": category}}],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "iterations": [
                        {"type": "message", "model": "claude-fable-5", "input_tokens": 10},
                        {"type": "fallback_message", "model": "claude-opus-4-8"},
                    ],
                },
            }
        )
        return reader.results()

    assert len(run("cyber")) == 1  # not a billed category: only the served message
    assert len(run("frontier_llm")) == 2  # billed category: the refusal is billed too


def test_anthropic_compaction_iteration_is_its_own_row():
    reader = AnthropicReader()
    reader.feed_json(
        {
            "id": "msg_c",
            "type": "message",
            "model": "claude-opus-5-5",
            "content": [],
            "usage": {
                "input_tokens": 23000,
                "output_tokens": 1000,
                "iterations": [
                    {"type": "compaction", "input_tokens": 180000, "output_tokens": 3500},
                    {"type": "message", "input_tokens": 23000, "output_tokens": 1000},
                ],
            },
        }
    )
    main, compaction = reader.results()
    assert main.input_tokens == 23000
    assert compaction.message_id == "msg_c#0"
    assert (compaction.model, compaction.input_tokens, compaction.output_tokens) == (
        "claude-opus-5-5",
        180000,
        3500,
    )


def test_anthropic_error_body_gives_nothing():
    reader = AnthropicReader()
    reader.feed_json({"type": "error", "error": {"type": "overloaded_error"}})
    assert reader.results() == []


# ---------------------------------------------------------------------------
# OpenAI details
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tier", "speed"),
    [
        (None, "standard"),
        ("default", "standard"),
        ("auto", "standard"),
        ("priority", "fast"),
        ("fast", "fast"),
        ("flex", "flex"),
        ("ultrafast", "ultrafast"),
        ("scale", "scale"),
    ],
)
def test_openai_speed(tier, speed):
    assert openai_speed(tier) == speed


def test_openai_chat_stream_usage_comes_from_the_last_chunk():
    reader = OpenAIReader("chat")
    _feed_stream(reader, openai_chat_stream())
    [call] = reader.results()
    assert call.message_id == "chatcmpl-TESTstream"
    assert call.input_tokens == 976 and call.cache_read == 1024


def test_openai_responses_json_counts_web_search_items_without_tool_usage():
    body = {k: v for k, v in OPENAI_RESPONSE.items() if k != "tool_usage"}
    reader = OpenAIReader("responses")
    reader.feed_json(body)
    [call] = reader.results()
    assert call.web_search_requests == 1  # one web_search_call output item


def test_openai_background_response_without_usage_gives_nothing():
    reader = OpenAIReader("responses")
    reader.feed_json({"id": "resp_bg", "object": "response", "status": "queued", "usage": None})
    assert reader.results() == []


def test_add_stream_usage_option():
    body, changed = add_stream_usage_option(b'{"stream": true, "stream_options": {"x": 1}}')
    assert changed and json.loads(body)["stream_options"] == {"x": 1, "include_usage": True}
    for unchanged in (
        b'{"stream": false}',
        b'{"messages": []}',
        b'{"stream": true, "stream_options": {"include_usage": true}}',
        b"not json",
        b"[1, 2]",
    ):
        assert add_stream_usage_option(unchanged) == (unchanged, False)


# ---------------------------------------------------------------------------
# Saving and pricing
# ---------------------------------------------------------------------------


def _openai_call(model="gpt-5.4", tier="default", message_id="resp_s1"):
    reader = OpenAIReader("responses")
    reader.feed_json(
        {
            "id": message_id,
            "object": "response",
            "model": model,
            "service_tier": tier,
            "usage": {"input_tokens": 100_000, "output_tokens": 0},
        }
    )
    return reader.results()


def test_save_calls_prices_flex_and_flags_unknown_tiers(session_factory, book):
    save_calls(session_factory, book, _openai_call(tier="flex", message_id="r_flex"))
    save_calls(session_factory, book, _openai_call(tier="ultrafast", message_id="r_ultra"))
    save_calls(session_factory, book, _openai_call(model="gpt-imaginary", message_id="r_unk"))
    flex, ultra, unknown = events(session_factory)
    # gpt-5.4 Flex input: $1.25 per MTok (half the $2.50 Standard price)
    assert flex.cost_status == "ok" and flex.cost_usd == pytest.approx(0.125)
    assert ultra.cost_status == "pricing_error" and ultra.cost_usd is None
    assert unknown.cost_status == "unknown_model" and unknown.cost_usd is None  # never $0


def test_save_calls_dedupes_against_existing_rows(session_factory, book):
    calls = _openai_call(message_id="resp_dup")
    assert len(save_calls(session_factory, book, calls)) == 1
    assert save_calls(session_factory, book, calls) == []
    assert len(events(session_factory)) == 1


def test_strip_mode_keeps_forwarding_after_usage_reading_breaks():
    class BrokenReader(OpenAIReader):
        def feed_event(self, event, data):
            raise RuntimeError("reader bug")

    tap = UsageTap(BrokenReader("chat"), "text/event-stream", None, strip_usage_chunk=True)
    stream = b"".join(openai_chat_stream(with_usage_chunk=True))
    out = b"".join(tap.feed(stream[i : i + 5]) for i in range(0, len(stream), 5)) + tap.flush()
    assert out == b"".join(openai_chat_stream(with_usage_chunk=False))
