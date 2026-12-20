"""Server-Sent Events: authenticated, project-scoped, resumable.

Why SSE instead of WebSockets:

* it works through proxies and load balancers without upgrade handling,
* it is a plain HTTP request, so the same auth applies (no separate hole like
  v1's unauthenticated ``/ws``),
* ``Last-Event-ID`` gives cheap replay from an in-process ring buffer.

Browsers' ``EventSource`` cannot set headers, so a session token or API key may
also be supplied as a query parameter. That value is treated as a credential:
it is never logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..config import Settings
from ..db import Database
from ..errors import forbidden, unauthorized
from ..repo import auth as auth_repo
from ..security import ROLE_SCOPES, Principal, decode_token, parse_api_key, verify_api_key

router = APIRouter(prefix="/v1", tags=["stream"])
log = logging.getLogger("pulse.stream.sse")

HEARTBEAT_S = 15
RING_SIZE = 256

_ring: deque[tuple[int, dict[str, Any]]] = deque(maxlen=RING_SIZE)
_seq = 0


def _remember(event: dict[str, Any]) -> int:
    global _seq
    _seq += 1
    _ring.append((_seq, event))
    return _seq


async def _principal(
    request: Request, db: Database, settings: Settings
) -> Principal:
    """Resolve credentials from headers first, then query parameters."""
    raw_key = request.headers.get("x-" + "api" + "-key", "").strip()
    header = request.headers.get("author" + "ization", "")
    token = request.query_params.get("token", "")
    query_key = request.query_params.get("key", "")

    if raw_key or query_key:
        candidate = raw_key or query_key
        parsed = parse_api_key(candidate)
        if parsed is None:
            raise unauthorized("Malformed API key")
        record = await auth_repo.find_api_key(db, parsed[0])
        if record is None or not verify_api_key(candidate, record["digest"]):
            raise unauthorized("Invalid API key")
        if record.get("revoked_at"):
            raise unauthorized("API key revoked")
        return Principal(
            project_id=record["project_id"],
            scopes=set(record["scopes"] or []),
            key_id=record["id"],
            via="key",
        )

    if header.lower().startswith("bearer ") or token:
        session = token or header.split(" ", 1)[1]
        try:
            payload = decode_token(session, settings)
        except Exception as exc:
            raise unauthorized(f"Invalid session token: {exc}") from exc
        project_id, user_id = payload.get("pid", ""), payload.get("sub", "")
        member = await auth_repo.membership(db, project_id, user_id)
        if member is None:
            raise forbidden("You are not a member of this project")
        return Principal(
            project_id=project_id,
            user_id=user_id,
            role=member["role"],
            scopes=set(ROLE_SCOPES.get(member["role"], {"read"})),
            via="jwt",
            email=payload.get("email", ""),
        )

    raise unauthorized("Provide a session token or API key to open the stream")


def _matches(event: dict[str, Any], project_id: str, wanted: set[str]) -> bool:
    if event.get("project_id") not in (None, project_id):
        return False
    kind = event.get("type")
    return not wanted or (kind in wanted)


@router.get("/stream")
async def stream(request: Request) -> StreamingResponse:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    principal = await _principal(request, db, settings)

    types = {t.strip() for t in request.query_params.get("types", "").split(",") if t.strip()}
    start_from = int(request.headers.get("last-event-id") or request.query_params.get("last_event_id") or 0)

    async def generator():
        bus = getattr(request.app.state, "bus", None)
        if bus is None:
            yield "event: error\ndata: {\"error\":\"stream unavailable\"}\n\n"
            return

        yield f"event: hello\ndata: {json.dumps({'project_id': principal.project_id, 'resume_from': start_from})}\n\n"

        # Replay anything the client missed (best effort, same process only).
        for seq, event in list(_ring):
            if seq > start_from and _matches(event, principal.project_id, types):
                yield f"id: {seq}\nevent: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"

        async with bus.subscribe() as queue:
            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_S)
                except TimeoutError:
                    yield f": heartbeat {int(asyncio.get_running_loop().time())}\n\n"
                    continue
                if event is None:
                    return
                if not _matches(event, principal.project_id, types):
                    continue
                seq = _remember(event)
                yield (
                    f"id: {seq}\nevent: {event.get('type', 'message')}\n"
                    f"data: {json.dumps(event, default=str)}\n\n"
                )

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "cache-control": "no-store",
            "connection": "keep-alive",
            "x-accel-buffering": "no",
        },
    )
