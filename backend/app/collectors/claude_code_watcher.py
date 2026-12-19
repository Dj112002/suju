"""Claude Code log watcher (Architecture.md section 3.1).

Claude Code writes one JSON object per line to
    ~/.claude/projects/<project-folder>/<session-id>.jsonl
and sub-agent transcripts to
    ~/.claude/projects/<project-folder>/<session-id>/subagents/agent-<id>.jsonl

Every API response shows up as one or more lines with "type": "assistant". The same
response can be written on several lines (one per content block), all with the same
`message.id` and the same `usage`, so we DEDUPLICATE BY MESSAGE ID.

What we read from a line (and nothing else):
    message.id, message.model, message.usage.{input_tokens, output_tokens,
    cache_creation_input_tokens, cache_creation.ephemeral_5m/1h_input_tokens,
    cache_read_input_tokens, output_tokens_details.thinking_tokens,
    server_tool_use.web_search_requests, speed, inference_geo},
    timestamp, sessionId, isSidechain, and the project folder name from the file path.
We never read, store or print `message.content` (the prompt / response text).

This module only ever OPENS FILES FOR READING under ~/.claude. Progress (how many bytes
of each file we have processed) is stored in our own database, table `ingest_files`.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.cost.prices import PriceBook
from app.cost.service import price_event
from app.db.models import IngestFile, UsageEvent

SOURCE = "claude_code"
PROVIDER = "anthropic"
SYNTHETIC_MODEL = "<synthetic>"  # Claude Code's own placeholder messages: no API call, $0

# Token fields that are merged (max) when the same message id appears again.
_TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "cache_write_5m",
    "cache_write_1h",
    "cache_read",
    "web_search_requests",
)


# ---------------------------------------------------------------------------
# Parsing one line
# ---------------------------------------------------------------------------


@dataclass
class ParsedMessage:
    """Usage numbers of one assistant message, as read from the log (no text)."""

    message_id: str
    model: str
    ts: datetime  # timezone-aware UTC
    session_id: str | None = None
    project: str | None = None
    is_subagent: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    cache_read: int = 0
    web_search_requests: int = 0
    speed: str | None = None
    inference_geo: str | None = None

    def absorb(self, other: ParsedMessage) -> None:
        """Merge a duplicate line of the same message: keep the largest numbers.

        (Today all duplicate lines carry identical usage; older Claude Code versions
        wrote partial output counts while streaming, so "largest" is the safe choice.)
        """
        for name in _TOKEN_FIELDS:
            setattr(self, name, max(getattr(self, name), getattr(other, name)))


def _int(value: object) -> int:
    """Token counts as int; missing / weird values count as 0."""
    return value if isinstance(value, int) and value > 0 else 0


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def parse_line(line: str | bytes, project: str | None = None) -> ParsedMessage | None:
    """Parse one .jsonl line. Returns None if it isn't a billable assistant message.

    Raises ValueError if the line is not valid JSON.
    """
    record = json.loads(line)
    if not isinstance(record, dict) or record.get("type") != "assistant":
        return None
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    usage = message.get("usage")
    model = message.get("model")
    if not isinstance(usage, dict) or not isinstance(model, str) or model == SYNTHETIC_MODEL:
        return None

    # The API message id is the dedupe key; requestId is a fallback for odd lines.
    message_id = message.get("id") or record.get("requestId")
    ts = _parse_ts(record.get("timestamp"))
    if not isinstance(message_id, str) or ts is None:
        return None

    # Cache writes: split into 5-minute and 1-hour when Claude Code gives the split.
    # Without the split, all writes count as 5-minute (the API's default TTL).
    cache_total = _int(usage.get("cache_creation_input_tokens"))
    split = usage.get("cache_creation")
    if isinstance(split, dict):
        cw_5m = _int(split.get("ephemeral_5m_input_tokens"))
        cw_1h = _int(split.get("ephemeral_1h_input_tokens"))
        if cw_5m + cw_1h < cache_total:  # be safe if the split is incomplete
            cw_5m = cache_total - cw_1h
    else:
        cw_5m, cw_1h = cache_total, 0

    details = usage.get("output_tokens_details")
    tools = usage.get("server_tool_use")
    speed = usage.get("speed")
    geo = usage.get("inference_geo")
    session_id = record.get("sessionId")

    return ParsedMessage(
        message_id=message_id,
        model=model,
        ts=ts,
        session_id=session_id if isinstance(session_id, str) else None,
        project=project,
        is_subagent=bool(record.get("isSidechain")),
        input_tokens=_int(usage.get("input_tokens")),
        output_tokens=_int(usage.get("output_tokens")),
        thinking_tokens=_int(details.get("thinking_tokens")) if isinstance(details, dict) else 0,
        cache_write_5m=cw_5m,
        cache_write_1h=cw_1h,
        cache_read=_int(usage.get("cache_read_input_tokens")),
        web_search_requests=(
            _int(tools.get("web_search_requests")) if isinstance(tools, dict) else 0
        ),
        speed=speed if isinstance(speed, str) else None,
        inference_geo=geo if isinstance(geo, str) else None,
    )


# ---------------------------------------------------------------------------
# Reading files and saving to the database
# ---------------------------------------------------------------------------


@dataclass
class IngestStats:
    files_read: int = 0
    lines_read: int = 0
    bad_lines: int = 0  # not valid JSON (skipped)
    new_events: int = 0
    updated_events: int = 0  # a known message id came back with bigger numbers
    duplicates: int = 0  # a known message id with nothing new (already counted)
    # The events created/updated in this run (for `watch` to print). Not counted in +=.
    changed: list[UsageEvent] = field(default_factory=list, repr=False)

    def __iadd__(self, other: IngestStats) -> IngestStats:
        for f in fields(self):
            if f.name == "changed":
                self.changed.extend(other.changed)
            else:
                setattr(self, f.name, getattr(self, f.name) + getattr(other, f.name))
        return self


def project_name_for(path: Path, projects_dir: Path) -> str | None:
    """The Claude Code project folder name (first folder under ~/.claude/projects)."""
    try:
        parts = path.resolve().relative_to(projects_dir.resolve()).parts
    except ValueError:
        return None
    return parts[0] if len(parts) > 1 else None


def find_log_files(projects_dir: Path) -> list[Path]:
    """All Claude Code transcripts, including sub-agent ones, oldest first."""
    if not projects_dir.is_dir():
        return []
    files = [p for p in projects_dir.rglob("*.jsonl") if p.is_file()]
    return sorted(files, key=lambda p: (p.stat().st_mtime, str(p)))


def _chunks(items: list[str], size: int = 500) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _save_messages(
    db: Session, messages: dict[str, ParsedMessage], book: PriceBook, stats: IngestStats
) -> None:
    """Insert new messages, update known ones only if they grew, then price them."""
    ids = list(messages)
    existing: dict[str, UsageEvent] = {}
    for chunk in _chunks(ids):
        query = select(UsageEvent).where(UsageEvent.message_id.in_(chunk))
        existing.update({e.message_id: e for e in db.scalars(query)})

    for message_id, msg in messages.items():
        event = existing.get(message_id)
        if event is not None:
            grew = any(getattr(msg, n) > getattr(event, n) for n in _TOKEN_FIELDS)
            if not grew:
                stats.duplicates += 1
                continue
            for n in _TOKEN_FIELDS:
                setattr(event, n, max(getattr(msg, n), getattr(event, n)))
            price_event(event, book)
            stats.updated_events += 1
            stats.changed.append(event)
            continue

        event = UsageEvent(
            source=SOURCE,
            provider=PROVIDER,
            model=msg.model,
            message_id=message_id,
            session_id=msg.session_id,
            project=msg.project,
            is_subagent=msg.is_subagent,
            ts=msg.ts.replace(tzinfo=None),  # stored as naive UTC
            speed=msg.speed,
            inference_geo=msg.inference_geo,
            **{n: getattr(msg, n) for n in _TOKEN_FIELDS},
        )
        price_event(event, book)
        db.add(event)
        stats.new_events += 1
        stats.changed.append(event)


def ingest_file(db: Session, path: Path, projects_dir: Path, book: PriceBook) -> IngestStats:
    """Read the new part of one .jsonl file and save its messages.

    Only complete lines (ending in a newline) are processed; a half-written last line
    is left for the next run. The new byte offset is saved in the same transaction as
    the events, so a crash can't make us count something twice. (Even if it did, the
    unique message_id would stop a double count.)
    """
    stats = IngestStats()
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return stats

    key = str(path.resolve())
    progress = db.get(IngestFile, key)
    offset = 0
    if progress is not None and progress.inode == st.st_ino and progress.offset <= st.st_size:
        offset = progress.offset  # same file, continue where we stopped
    if offset >= st.st_size:
        return stats

    with open(path, "rb") as fh:  # read-only
        fh.seek(offset)
        data = fh.read()
    last_newline = data.rfind(b"\n")
    if last_newline == -1:
        return stats  # no complete line yet
    complete = data[: last_newline + 1]

    project = project_name_for(path, projects_dir)
    messages: dict[str, ParsedMessage] = {}
    for raw in complete.splitlines():
        if not raw.strip():
            continue
        stats.lines_read += 1
        try:
            msg = parse_line(raw, project)
        except ValueError:
            stats.bad_lines += 1
            continue
        if msg is None:
            continue
        if msg.message_id in messages:
            messages[msg.message_id].absorb(msg)
        else:
            messages[msg.message_id] = msg

    _save_messages(db, messages, book, stats)

    if progress is None:
        progress = IngestFile(path=key)
        db.add(progress)
    progress.inode = st.st_ino
    progress.offset = offset + last_newline + 1
    db.commit()
    stats.files_read = 1
    return stats


def import_all(db: Session, projects_dir: Path, book: PriceBook) -> IngestStats:
    """One-shot import: read everything new in every transcript file."""
    total = IngestStats()
    for path in find_log_files(projects_dir):
        total += ingest_file(db, path, projects_dir, book)
    return total


def watch_projects(
    session_factory: sessionmaker[Session],
    projects_dir: Path,
    book: PriceBook,
    on_batch: Callable[[IngestStats], None] | None = None,
    stop_event: threading.Event | None = None,
    force_polling: bool | None = None,
) -> None:
    """Watch the Claude Code folder and ingest files as they grow (blocks until stopped).

    Call `import_all` first to catch up; this only reacts to changes after it starts.
    Stop with Ctrl+C, or by setting `stop_event` (used by the tests).
    """
    from watchfiles import Change, watch  # imported here so tests of other parts stay light

    def only_jsonl(change: Change, path: str) -> bool:
        return change != Change.deleted and path.endswith(".jsonl")

    for changes in watch(
        projects_dir,
        watch_filter=only_jsonl,
        stop_event=stop_event,
        recursive=True,
        force_polling=force_polling,
    ):
        paths = sorted({Path(p) for _change, p in changes})
        stats = IngestStats()
        with session_factory() as db:
            for path in paths:
                stats += ingest_file(db, path, projects_dir, book)
        if on_batch is not None:
            on_batch(stats)
