"""Live updates for the dashboard and the pet: GET /api/stream (Server-Sent Events).

SSE is a long HTTP response that the server keeps writing to. In the browser:

    const es = new EventSource("/api/stream");
    es.addEventListener("usage", (e) => console.log(JSON.parse(e.data)));

Events sent:
    hello    once on connect:  {"mood": {...}, "usd_left_total": 6.4}
    usage    each new usage row: {"event": {...numbers...}, "cost_usd": 0.84,
                                  "mood": {...}, "usd_left_total": 6.39}   (id = row id)
    mood     whenever SuJu's mood changes: {"mood": "worried", "reason": "..."}
    refresh  many rows arrived at once (e.g. a big import): reload the summary instead

How it works: every few seconds we look in the database for rows with a bigger id than
the last one sent. That works no matter who wrote them (log watcher, proxy, the CLI in
another terminal). FastAPI sends keep-alive pings by itself. If the connection drops,
the browser reconnects and sends `Last-Event-ID`, so nothing is missed.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterable
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy import func, select

from app.api.routes_summary import current_snapshot
from app.api.schemas import MoodOut, UsageEventOut
from app.auth.pet_token import is_pet_request
from app.auth.sessions import SESSION_COOKIE, load_session
from app.db.models import UsageEvent

router = APIRouter(prefix="/api", tags=["stream"])

MAX_EVENTS_PER_POLL = 50


def stream_reader(request: Request) -> None:
    """The login cookie or the desktop pet's token. The login check uses its own short
    DB session (the stream stays open a long time and shouldn't keep a database
    connection busy all that while)."""
    if is_pet_request(request):
        return
    state = request.app.state
    with state.session_factory() as db:
        user = load_session(db, request.cookies.get(SESSION_COOKIE), state.web_settings)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")


RETRY_MS = 3000  # browser waits this long before reconnecting


def _poll(request: Request, after_id: int | None) -> dict[str, Any]:
    """One look at the database (runs in a worker thread; SQLAlchemy here is blocking)."""
    state = request.app.state
    with state.session_factory() as db:
        newest_id = db.scalar(select(func.max(UsageEvent.id))) or 0
        rows: list[UsageEvent] = []
        if after_id is not None and newest_id > after_id:
            rows = list(
                db.scalars(
                    select(UsageEvent)
                    .where(UsageEvent.id > after_id)
                    .order_by(UsageEvent.id)
                    .limit(MAX_EVENTS_PER_POLL + 1)
                )
            )
        snap = current_snapshot(
            db, state.mood_rules, state.presets, getattr(state, "user_active_at", None)
        )
        return {
            "newest_id": newest_id,
            "rows": [UsageEventOut.model_validate(r).model_dump(mode="json") for r in rows],
            "mood": MoodOut.model_validate(snap.mood).model_dump(),
            "usd_left_total": snap.usd_left_total,
        }


@router.get("/stream", response_class=EventSourceResponse)
async def stream(
    request: Request,
    _reader: Annotated[None, Depends(stream_reader)],
    last_event_id: Annotated[str | None, Header()] = None,
) -> AsyncIterable[ServerSentEvent]:
    web = request.app.state.web_settings
    started = time.monotonic()

    # Where to start: after the last row this browser saw (reconnect), else "from now".
    after_id = int(last_event_id) if last_event_id and last_event_id.isdigit() else None
    first = await run_in_threadpool(_poll, request, None)
    if after_id is None or after_id > first["newest_id"]:
        after_id = first["newest_id"]
    last_mood = first["mood"]
    yield ServerSentEvent(
        event="hello",
        data={"mood": last_mood, "usd_left_total": first["usd_left_total"]},
        retry=RETRY_MS,
    )

    while True:
        if await request.is_disconnected():
            break
        if web.stream_max_seconds is not None:
            if time.monotonic() - started >= web.stream_max_seconds:
                break  # the browser reconnects by itself (with Last-Event-ID)

        got = await run_in_threadpool(_poll, request, after_id)
        rows = got["rows"]
        if len(rows) > MAX_EVENTS_PER_POLL:
            yield ServerSentEvent(event="refresh", data={"new_rows": got["newest_id"] - after_id})
            after_id = got["newest_id"]
        else:
            for row in rows:
                yield ServerSentEvent(
                    event="usage",
                    id=str(row["id"]),
                    data={
                        "event": row,
                        "cost_usd": row["cost_usd"],
                        "mood": got["mood"],
                        "usd_left_total": got["usd_left_total"],
                    },
                )
                after_id = row["id"]
        if got["mood"] != last_mood:
            last_mood = got["mood"]
            yield ServerSentEvent(event="mood", data=last_mood)

        await anyio.sleep(web.stream_poll_seconds)
