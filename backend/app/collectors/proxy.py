"""Proxy collector: read `usage` out of Anthropic / OpenAI responses and save it (Phase 5).

The local proxy (app/proxy/) forwards your API calls and hands every response to one
of the "readers" below while the bytes stream past:

    reader = reader_for("anthropic", "v1/messages")    # None = not a billable endpoint
    reader.feed_json(body_dict)                         # a normal JSON response, or
    reader.feed_event(event_name, data_text)            # one server-sent event (streaming)
    calls = reader.results()                            # -> list[CallUsage]
    save_calls(session_factory, book, calls)            # -> usage_events rows

What is read (and nothing else):
  * ids, model names, `usage` numbers, the service tier / speed, web-search counts,
    and for Anthropic's server-side fallback the refusal category of the handoff.
  * Prompt and response TEXT is never looked at, stored or logged. (Events that carry
    text pass through `feed_event`, but only the fields above are picked out of them.)

Where the numbers come from (checked against the official docs on 2026-12-12):

Anthropic (POST /v1/messages)
  JSON:      message.usage
  Streaming: `message_start` carries the Message with its starting usage (input and
             cache tokens, the 5m/1h cache split, speed, inference_geo). `message_delta`
             carries CUMULATIVE totals (output_tokens, and sometimes updated input /
             cache / server_tool_use counts), so later values replace earlier ones.
  usage.iterations (beta features): `compaction` steps and refused attempts before a
             server-side fallback are billed separately from the top-level usage, so
             each one becomes its own row ("<message id>#<n>").

OpenAI (POST /v1/chat/completions and POST /v1/responses)
  Chat JSON:       usage.prompt_tokens / completion_tokens (+ *_details)
  Chat streaming:  only if the request had stream_options.include_usage = true: one
                   extra chunk with `choices: []` and the usage (the proxy can add that
                   option for you; see app/proxy/app.py).
  Responses JSON:  usage.input_tokens / output_tokens (+ *_details), tool_usage
  Responses SSE:   the `response.completed` (or .incomplete / .failed) event carries the
                   whole Response object including usage.
  OpenAI's input_tokens INCLUDES cached reads and cache writes, so:
      ordinary input = input_tokens - cached_tokens - cache_write_tokens
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.cost.prices import PriceBook
from app.cost.service import price_event
from app.db.models import UsageEvent, utcnow

log = logging.getLogger("suju.proxy")

SOURCE = "proxy"

# Anthropic: a refusal that happens BEFORE any output is only billed for these
# categories (docs: "How refusals are billed", as of September 2026).
BILLED_REFUSAL_CATEGORIES = frozenset({"bio", "frontier_llm", "reasoning_extraction"})


# ---------------------------------------------------------------------------
# The result: one billable API call
# ---------------------------------------------------------------------------


@dataclass
class CallUsage:
    """Usage numbers of one billed call, in SuJu's columns (no text, no keys)."""

    provider: str  # "anthropic" / "openai"
    message_id: str  # provider id (msg_..., chatcmpl-..., resp_...): the dedupe key
    model: str
    input_tokens: int = 0  # ordinary (uncached) input only
    output_tokens: int = 0  # includes thinking / reasoning tokens
    thinking_tokens: int = 0  # part of output_tokens, for information
    cache_write_5m: int = 0  # Anthropic 5-minute write / OpenAI 30-minute write
    cache_write_1h: int = 0  # Anthropic 1-hour write / OpenAI 12-hour write
    cache_read: int = 0
    web_search_requests: int = 0
    speed: str | None = None  # "standard" / "fast" / "flex" / other tier name
    inference_geo: str | None = None
    complete: bool = True  # False = the stream ended early; numbers are a lower bound


def _int(value: object) -> int:
    """Token counts as int; missing / weird values count as 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


class UsageReader:
    """Base class. Subclasses pick the usage out of one provider's responses."""

    provider = ""

    def feed_json(self, body: Any) -> None:  # a complete (non-streaming) JSON response
        raise NotImplementedError

    def feed_event(self, event: str | None, data: str) -> None:  # one SSE event
        raise NotImplementedError

    def results(self) -> list[CallUsage]:
        raise NotImplementedError

    @staticmethod
    def _json(data: str) -> dict | None:
        try:
            value = json.loads(data)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None


class AnthropicReader(UsageReader):
    """Messages API: JSON responses and SSE streams."""

    provider = "anthropic"

    def __init__(self) -> None:
        self.message_id: str | None = None
        self.model: str | None = None
        self.usage: dict = {}  # merged usage (message_start, then message_delta totals)
        self.fallback_categories: list[str | None] = []  # refusal category per handoff
        self.fallback_to_model: str | None = None
        self.finished = False  # saw a full JSON message or `message_stop`

    # -- non-streaming --------------------------------------------------------
    def feed_json(self, body: Any) -> None:
        body = _dict(body)
        if body.get("type") != "message":
            return  # an error body or something else: nothing billed to record
        self._start(body)
        for block in body.get("content") or []:
            self._content_block(block)
        self.finished = True

    # -- streaming --------------------------------------------------------------
    def feed_event(self, event: str | None, data: str) -> None:
        payload = self._json(data)
        if payload is None:
            return
        kind = payload.get("type")
        if kind == "message_start":
            self._start(_dict(payload.get("message")))
        elif kind == "message_delta":
            # Totals so far: a later value replaces the earlier one.
            for key, value in _dict(payload.get("usage")).items():
                if value is not None:
                    self.usage[key] = value
        elif kind == "content_block_start":
            self._content_block(payload.get("content_block"))
        elif kind == "message_stop":
            self.finished = True

    def _start(self, message: dict) -> None:
        self.message_id = _str(message.get("id")) or self.message_id
        self.model = _str(message.get("model")) or self.model
        self.usage.update({k: v for k, v in _dict(message.get("usage")).items() if v is not None})

    def _content_block(self, block: object) -> None:
        # Only the `fallback` marker block is read (model + refusal category); never text.
        block = _dict(block)
        if block.get("type") == "fallback":
            self.fallback_categories.append(_str(_dict(block.get("trigger")).get("category")))
            self.fallback_to_model = _str(_dict(block.get("to")).get("model"))

    # -- result -----------------------------------------------------------------
    def results(self) -> list[CallUsage]:
        if self.message_id is None or self.model is None or not self.usage:
            return []
        usage = self.usage
        iterations = [_dict(it) for it in usage.get("iterations") or []]
        fallback_positions = [
            i for i, it in enumerate(iterations) if it.get("type") == "fallback_message"
        ]

        # The model that produced the returned message (differs after a fallback).
        served_model = self.model
        if fallback_positions:
            served_model = _str(iterations[fallback_positions[-1]].get("model")) or served_model
        elif self.fallback_to_model:
            served_model = self.fallback_to_model

        speed = _str(usage.get("speed"))
        geo = _str(usage.get("inference_geo"))
        main = self._call(self.message_id, served_model, usage, speed, geo)
        main.complete = self.finished
        calls = [main]

        # Billed steps that the top-level usage does NOT include.
        categories = iter(self.fallback_categories)
        last_fallback = fallback_positions[-1] if fallback_positions else -1
        for i, it in enumerate(iterations):
            kind = it.get("type")
            billed = False
            if kind == "compaction":
                billed = True
            elif kind == "message" and i < last_fallback:
                # An attempt that refused before a fallback model took over.
                category = next(categories, None)
                billed = _int(it.get("output_tokens")) > 0 or category in BILLED_REFUSAL_CATEGORIES
            if billed:
                model = _str(it.get("model")) or self.model
                calls.append(self._call(f"{self.message_id}#{i}", model, it, speed, geo))
        return calls

    @staticmethod
    def _call(
        message_id: str, model: str, usage: dict, speed: str | None, geo: str | None
    ) -> CallUsage:
        # Cache writes: use the 5m/1h split when given. Without it, all writes count as
        # 5-minute writes (the API's default TTL). Same rule as the Claude Code watcher.
        cache_total = _int(usage.get("cache_creation_input_tokens"))
        split = usage.get("cache_creation")
        if isinstance(split, dict):
            cw_5m = _int(split.get("ephemeral_5m_input_tokens"))
            cw_1h = _int(split.get("ephemeral_1h_input_tokens"))
            if cw_5m + cw_1h < cache_total:  # e.g. message_delta raised the total later
                cw_5m = cache_total - cw_1h
        else:
            cw_5m, cw_1h = cache_total, 0
        details = _dict(usage.get("output_tokens_details"))
        tools = _dict(usage.get("server_tool_use"))
        return CallUsage(
            provider="anthropic",
            message_id=message_id,
            model=model,
            input_tokens=_int(usage.get("input_tokens")),
            output_tokens=_int(usage.get("output_tokens")),
            thinking_tokens=_int(details.get("thinking_tokens")),
            cache_write_5m=cw_5m,
            cache_write_1h=cw_1h,
            cache_read=_int(usage.get("cache_read_input_tokens")),
            web_search_requests=_int(tools.get("web_search_requests")),
            speed=speed,
            inference_geo=geo,
        )


def openai_speed(service_tier: object) -> str:
    """Map OpenAI's `service_tier` (from the RESPONSE) to SuJu's `speed` column.

    "priority" / "fast" -> "fast" (Fast mode, formerly Priority processing)
    "flex"              -> "flex"
    "default" / "auto" / missing -> "standard"
    anything else (e.g. "ultrafast", "scale") is kept as-is; the cost engine has no
    price for it, so the call is flagged "pricing_error" instead of being under-priced.
    """
    tier = _str(service_tier)
    if tier in (None, "default", "auto", "standard"):
        return "standard"
    if tier in ("priority", "fast"):
        return "fast"
    return tier


class OpenAIReader(UsageReader):
    """Chat Completions and Responses API: JSON responses and SSE streams."""

    provider = "openai"

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint  # "chat" or "responses"
        self.call: CallUsage | None = None
        # Chat streaming: id / model / tier come on every chunk, usage on the last one.
        self._chat_id: str | None = None
        self._chat_model: str | None = None
        self._chat_tier: str | None = None
        self.saw_stream = False

    def feed_json(self, body: Any) -> None:
        body = _dict(body)
        if self.endpoint == "chat":
            if body.get("object") == "chat.completion":
                self._chat_seen(body)
                self._chat_usage(body.get("usage"))
        elif body.get("object") == "response":
            self._response(body)

    def feed_event(self, event: str | None, data: str) -> None:
        self.saw_stream = True
        if data.strip() == "[DONE]":
            return
        payload = self._json(data)
        if payload is None:
            return
        if self.endpoint == "chat":
            if payload.get("object") == "chat.completion.chunk":
                self._chat_seen(payload)
                self._chat_usage(payload.get("usage"))
        elif payload.get("type") in (
            "response.completed",
            "response.incomplete",
            "response.failed",
        ):
            self._response(_dict(payload.get("response")))

    # -- Chat Completions -------------------------------------------------------
    def _chat_seen(self, body: dict) -> None:
        self._chat_id = _str(body.get("id")) or self._chat_id
        self._chat_model = _str(body.get("model")) or self._chat_model
        self._chat_tier = _str(body.get("service_tier")) or self._chat_tier

    def _chat_usage(self, usage: object) -> None:
        if not isinstance(usage, dict) or self._chat_model is None:
            return  # streaming chunks carry "usage": null until the last one
        prompt = _dict(usage.get("prompt_tokens_details"))
        completion = _dict(usage.get("completion_tokens_details"))
        self.call = _openai_call(
            message_id=self._chat_id,
            model=self._chat_model,
            total_input=_int(usage.get("prompt_tokens")),
            cached=_int(prompt.get("cached_tokens")),
            writes=_int(prompt.get("cache_write_tokens")),
            write_split=None,  # Chat Completions only has 30-minute writes
            output=_int(usage.get("completion_tokens")),
            reasoning=_int(completion.get("reasoning_tokens")),
            service_tier=self._chat_tier,
            web_searches=0,
        )

    # -- Responses API ------------------------------------------------------------
    def _response(self, body: dict) -> None:
        usage = body.get("usage")
        model = _str(body.get("model"))
        if not isinstance(usage, dict) or model is None:
            return  # e.g. a background request that is still queued
        details_in = _dict(usage.get("input_tokens_details"))
        details_out = _dict(usage.get("output_tokens_details"))
        split = details_in.get("cache_write_tokens_details")
        write_split = None
        if isinstance(split, dict):
            write_split = (_int(split.get("ttl_30m_tokens")), _int(split.get("ttl_12h_tokens")))
        self.call = _openai_call(
            message_id=_str(body.get("id")),
            model=model,
            total_input=_int(usage.get("input_tokens")),
            cached=_int(details_in.get("cached_tokens")),
            writes=_int(details_in.get("cache_write_tokens")),
            write_split=write_split,
            output=_int(usage.get("output_tokens")),
            reasoning=_int(details_out.get("reasoning_tokens")),
            service_tier=body.get("service_tier"),
            web_searches=_web_searches(body),
        )

    def results(self) -> list[CallUsage]:
        return [self.call] if self.call is not None else []


def _web_searches(response: dict) -> int:
    """Billable web searches of one Response.

    Preferred: tool_usage.web_search.num_requests ("counts billable searches").
    Fallback for responses without tool_usage: count `web_search_call` output items.
    """
    tool_usage = response.get("tool_usage")
    if isinstance(tool_usage, dict):
        return _int(_dict(tool_usage.get("web_search")).get("num_requests"))
    output = response.get("output") or []
    return sum(1 for item in output if _dict(item).get("type") == "web_search_call")


def _openai_call(
    *,
    message_id: str | None,
    model: str,
    total_input: int,
    cached: int,
    writes: int,
    write_split: tuple[int, int] | None,
    output: int,
    reasoning: int,
    service_tier: object,
    web_searches: int,
) -> CallUsage:
    if write_split is not None and sum(write_split) > 0:
        w_30m, w_12h = write_split
        if w_30m + w_12h < writes:  # be safe if the split is incomplete
            w_30m = writes - w_12h
    else:
        w_30m, w_12h = writes, 0
    return CallUsage(
        provider="openai",
        # Every real response has an id; the fallback only guards against odd bodies.
        message_id=message_id or f"proxy-{uuid.uuid4().hex}",
        model=model,
        input_tokens=max(total_input - cached - w_30m - w_12h, 0),
        output_tokens=output,
        thinking_tokens=reasoning,
        cache_write_5m=w_30m,
        cache_write_1h=w_12h,
        cache_read=cached,
        web_search_requests=web_searches,
        speed=openai_speed(service_tier),
    )


def reader_for(provider: str, method: str, path: str) -> UsageReader | None:
    """The reader for a billable endpoint, or None (the call is just forwarded).

    `path` is the upstream path without the query string, e.g. "v1/messages".
    Only endpoints that generate tokens are tracked; count_tokens, batches, model
    lists, file uploads, GET /v1/responses/{id}, ... are passed through untouched.
    """
    if method.upper() != "POST":
        return None
    path = path.strip("/")
    if provider == "anthropic" and path == "v1/messages":
        return AnthropicReader()
    if provider == "openai" and path == "v1/chat/completions":
        return OpenAIReader("chat")
    if provider == "openai" and path == "v1/responses":
        return OpenAIReader("responses")
    return None


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------


def save_calls(
    session_factory: sessionmaker[Session], book: PriceBook, calls: list[CallUsage]
) -> list[UsageEvent]:
    """Insert one `usage_events` row per call (source="proxy"), priced by the cost engine.

    Deduplicates by provider message id: a call that is already stored (for example
    the same Claude message also seen by the Claude Code watcher) is skipped.
    Returns the rows that were actually added.
    """
    added: list[UsageEvent] = []
    with session_factory() as db:
        for call in calls:
            query = select(UsageEvent.id).where(UsageEvent.message_id == call.message_id)
            if db.scalar(query) is not None:
                continue
            event = UsageEvent(
                source=SOURCE,
                provider=call.provider,
                model=call.model,
                message_id=call.message_id,
                session_id=None,
                project=None,
                is_subagent=False,
                ts=utcnow(),
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
                thinking_tokens=call.thinking_tokens,
                cache_write_5m=call.cache_write_5m,
                cache_write_1h=call.cache_write_1h,
                cache_read=call.cache_read,
                web_search_requests=call.web_search_requests,
                speed=call.speed,
                inference_geo=call.inference_geo,
            )
            price_event(event, book)
            db.add(event)
            try:
                db.commit()
            except IntegrityError:
                # Another request stored the same id a moment ago: already counted.
                db.rollback()
                continue
            added.append(event)
    return added
