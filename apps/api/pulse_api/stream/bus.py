"""Realtime fan-out across processes.

Producers call ``publish()`` which issues ``NOTIFY pulse_events``. Every API
worker holds one dedicated connection running ``LISTEN pulse_events`` and fans
the payload out to its own subscribers. That is what makes SSE correct with N
workers — the v1 design could only reach sockets held by the worker that
received the request.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import psycopg

from ..config import Settings
from ..db import Database

log = logging.getLogger("pulse.stream")
CHANNEL = "pulse_events"
MAX_PAYLOAD = 7000  # NOTIFY payloads must stay well under 8000 bytes


class StreamBus:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._listeners: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._listen(), name="pulse-stream-bus")
            log.info("stream bus listening on %s", CHANNEL)

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for q in list(self._listeners):
            q.put_nowait(None)

    # -- publisher ----------------------------------------------------------
    async def publish(self, event: dict[str, Any]) -> None:
        payload = json.dumps(event, default=str)
        if len(payload) > MAX_PAYLOAD:
            payload = json.dumps(
                {k: v for k, v in event.items() if k in ("type", "ts", "trace_id", "project_id")}
            )
        with contextlib.suppress(Exception):
            async with self._db.connection() as conn:
                await conn.execute("SELECT pg_notify(%s, %s)", (CHANNEL, payload))

    # -- subscriber ---------------------------------------------------------
    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue]:
        queue: asyncio.Queue = asyncio.Queue(maxsize=512)
        self._listeners.add(queue)
        try:
            yield queue
        finally:
            self._listeners.discard(queue)

    async def _listen(self) -> None:
        backoff = 1.0
        while not self._stopping:
            try:
                conn = await psycopg.AsyncConnection.connect(
                    self._settings.dsn, autocommit=True
                )
                await conn.execute(f"LISTEN {CHANNEL}")
                backoff = 1.0
                async for notify in conn.notifies():
                    if self._stopping:
                        break
                    try:
                        event = json.loads(notify.payload)
                    except json.JSONDecodeError:
                        continue
                    for queue in list(self._listeners):
                        try:
                            queue.put_nowait(event)
                        except asyncio.QueueFull:
                            log.warning("subscriber queue full; dropping event")
                await conn.close()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("listener connection lost, retrying in %.0fs", backoff, exc_info=True)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    @property
    def subscriber_count(self) -> int:
        return len(self._listeners)
