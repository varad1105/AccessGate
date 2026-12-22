import asyncio
from collections.abc import AsyncIterator
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.auth import AuthenticatedUser, require_role
from app.database import open_app_connection
from app.errors import ApiError

router = APIRouter(prefix="/api", tags=["events"])

HEARTBEAT_INTERVAL_SECONDS = 15.0
EVENT_POLL_INTERVAL_SECONDS = 0.25


def _parse_last_event_id(request: Request) -> int | None:
    raw = request.headers.get("last-event-id")
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", "Last-Event-ID must be a non-negative integer") from exc
    if value < 0:
        raise ApiError(422, "VALIDATION_ERROR", "Last-Event-ID must be a non-negative integer")
    return value


def _latest_event_id() -> int:
    with open_app_connection() as conn:
        row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM events").fetchone()
    return int(row["max_id"]) if row is not None else 0


def _fetch_events_since(user_id: str, last_id: int, limit: int = 200) -> list[dict[str, Any]]:
    with open_app_connection() as conn:
        return conn.execute(
            """
            SELECT id, request_id::text AS request_id, type, payload, at
            FROM events
            WHERE user_id = %s AND id > %s
            ORDER BY id ASC
            LIMIT %s
            """,
            (user_id, last_id, limit),
        ).fetchall()


def _format_sse_event(row: dict[str, Any]) -> str:
    data = json.dumps(
        {
            "id": row["id"],
            "request_id": row["request_id"],
            "type": row["type"],
            "payload": row["payload"],
            "at": row["at"].isoformat(),
        },
        separators=(",", ":"),
    )
    return f"id: {row['id']}\nevent: {row['type']}\ndata: {data}\n\n"


@router.get("/events")
async def stream_events(
    request: Request,
    user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
) -> StreamingResponse:
    explicit_last_id = _parse_last_event_id(request)
    # A fresh page load should only receive new events; the UI already fetched current
    # state. Explicit Last-Event-ID values (EventSource reconnects) replay missed events.
    last_id = (
        explicit_last_id
        if explicit_last_id is not None
        else await asyncio.to_thread(_latest_event_id)
    )
    stop_event: asyncio.Event | None = getattr(request.app.state, "stop_event", None)

    async def event_generator() -> AsyncIterator[str]:
        nonlocal last_id
        last_sent_at = time.monotonic()

        while True:
            if stop_event is not None and stop_event.is_set():
                break

            rows = await asyncio.to_thread(_fetch_events_since, user.id, last_id)
            if rows:
                for row in rows:
                    last_id = row["id"]
                    last_sent_at = time.monotonic()
                    yield _format_sse_event(row)
                continue

            now = time.monotonic()
            if now - last_sent_at >= HEARTBEAT_INTERVAL_SECONDS:
                last_sent_at = now
                yield ": heartbeat\n\n"

            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=EVENT_POLL_INTERVAL_SECONDS)
                    break
                except TimeoutError:
                    pass
            else:
                await asyncio.sleep(EVENT_POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
