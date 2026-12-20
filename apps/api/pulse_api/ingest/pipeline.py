"""Ingest queue and batcher.

Design:

* One bounded ``asyncio.Queue`` per process. When full, producers get
  ``ingest_full()`` — the API turns that into ``429 + Retry-After`` instead of
  silently dropping telemetry.
* A single consumer drains the queue into batches of ``ingest_batch_size`` or
  ``ingest_flush_ms``, whichever comes first, and writes them in one transaction.
* ``stop(flush=True)`` drains everything before exit, so a graceful SIGTERM never
  loses accepted spans.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

from ..config import Settings
from ..db import Database
from ..records import SpanRecord
from ..repo.spans import write_spans

log = logging.getLogger("pulse.ingest.pipeline")


class Metrics:
    def __init__(self) -> None:
        self.received = 0
        self.written = 0
        self.rejected = 0
        self.dropped = 0
        self.batches = 0
        self.queue_depth = 0
        self.write_errors = 0

    def render(self) -> list[str]:
        return [
            "# HELP pulse_ingest_spans_received_total Spans accepted into the queue.",
            "# TYPE pulse_ingest_spans_received_total counter",
            f"pulse_ingest_spans_received_total {self.received}",
            "# HELP pulse_ingest_spans_written_total Spans persisted.",
            "# TYPE pulse_ingest_spans_written_total counter",
            f"pulse_ingest_spans_written_total {self.written}",
            "# HELP pulse_ingest_spans_rejected_total Spans rejected by validation.",
            "# TYPE pulse_ingest_spans_rejected_total counter",
            f"pulse_ingest_spans_rejected_total {self.rejected}",
            "# HELP pulse_ingest_batches_total Write batches executed.",
            "# TYPE pulse_ingest_batches_total counter",
            f"pulse_ingest_batches_total {self.batches}",
            "# HELP pulse_ingest_write_errors_total Batch write failures.",
            "# TYPE pulse_ingest_write_errors_total counter",
            f"pulse_ingest_write_errors_total {self.write_errors}",
            "# HELP pulse_ingest_queue_depth Current queue depth.",
            "# TYPE pulse_ingest_queue_depth gauge",
            f"pulse_ingest_queue_depth {self.queue_depth}",
        ]


PIPELINE_METRICS = Metrics()


class IngestPipeline:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._queue: asyncio.Queue[SpanRecord] = asyncio.Queue(maxsize=settings.ingest_queue_max)
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._notify = None

    # -- lifecycle ----------------------------------------------------------
    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="pulse-ingest")
            log.info("ingest pipeline started (queue_max=%s)", self._settings.ingest_queue_max)

    async def stop(self, flush: bool = True) -> None:
        self._stopping = True
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=30 if flush else 2)
            except TimeoutError:
                self._task.cancel()
            self._task = None

    def set_notifier(self, fn) -> None:
        """Called with the batch after a successful write (used for NOTIFY + SSE)."""
        self._notify = fn

    # -- producer -----------------------------------------------------------
    def submit(self, spans: list[SpanRecord]) -> bool:
        """Enqueue the whole batch, or none of it.

        All-or-nothing keeps the 429 contract honest: a caller that receives
        ``429`` knows nothing was accepted, so it can retry the batch without
        wondering how much of it landed. (A partial accept made a client's own
        accounting drift — some runs reported *more* spans stored than accepted.)
        """
        if self._queue.qsize() + len(spans) > self._queue.maxsize:
            PIPELINE_METRICS.dropped += len(spans)
            PIPELINE_METRICS.queue_depth = self._queue.qsize()
            return False
        for span in spans:
            self._queue.put_nowait(span)
            PIPELINE_METRICS.received += 1
        PIPELINE_METRICS.queue_depth = self._queue.qsize()
        return True

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    @property
    def capacity(self) -> int:
        return self._settings.ingest_queue_max

    # -- consumer -----------------------------------------------------------
    async def _run(self) -> None:
        batch: list[SpanRecord] = []
        deadline: float | None = None
        while True:
            if self._stopping and self._queue.empty() and not batch:
                return
            timeout = None
            if batch:
                remaining = (deadline or 0) - time.monotonic()
                timeout = max(0.0, remaining)
            try:
                item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
                batch.append(item)
                if len(batch) == 1:
                    deadline = time.monotonic() + self._settings.ingest_flush_ms / 1000
                if len(batch) >= self._settings.ingest_batch_size:
                    await self._flush(batch)
                    batch = []
                    deadline = None
            except TimeoutError:
                if batch:
                    await self._flush(batch)
                    batch = []
                    deadline = None
            except asyncio.CancelledError:
                if batch:
                    await self._flush(batch)
                raise
            finally:
                PIPELINE_METRICS.queue_depth = self._queue.qsize()

    async def _flush(self, batch: list[SpanRecord]) -> None:
        if not batch:
            return
        batch_id = uuid.uuid4().hex
        try:
            written, trace_rows, session_rows = await write_spans(self._db, batch, batch_id)
            PIPELINE_METRICS.written += written
            PIPELINE_METRICS.batches += 1
            if self._notify is not None and written:
                try:
                    await self._notify(batch, trace_rows, session_rows)
                except Exception:  # notification must never break ingest
                    log.warning("notifier failed", exc_info=True)
        except Exception:
            PIPELINE_METRICS.write_errors += 1
            log.exception("batch write failed (spans=%d)", len(batch))
