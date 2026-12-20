"""Background worker: partitions, alert evaluation, scheduled evals, retention.

Runs as its own process (``pulse-worker``). It shares nothing with the API
except Postgres, which is what lets the API stay a stateless request/response
box and the worker own anything periodic.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import socket

from .alerts.deliver import deliver
from .alerts.evaluate import evaluate_project
from .config import get_settings
from .db import Database
from .errors import install_error_handlers  # noqa: F401  (import kept for symmetry)
from .evals.runner import run_all_scheduled
from .logging import configure_logging

log = logging.getLogger("pulse.worker")


class Worker:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.db = Database(self.settings)
        self.name = f"worker-{socket.gethostname()}-{os.getpid()}"
        self._stop = asyncio.Event()
        self.ticks = 0
        self.last_error: str | None = None

    async def ensure_partitions(self) -> int:
        try:
            made = await self.db.fetchval(
                "SELECT pulse_ensure_partitions(%s, %s)",
                (self.settings.partition_days_back, self.settings.partition_days_forward),
            )
            return int(made or 0)
        except Exception:
            log.warning("partition maintenance failed", exc_info=True)
            return 0

    async def projects(self) -> list[str]:
        rows = await self.db.fetch("SELECT id::text FROM projects")
        return [r["id"] for r in rows]

    async def evaluate_alerts(self) -> int:
        fired = 0
        for project_id in await self.projects():
            transitions = await evaluate_project(self.db, self.settings, project_id)
            if transitions:
                fired += len(transitions)
                await deliver(self.db, self.settings, project_id, transitions)
                await self.db.execute(
                    "SELECT pg_notify('pulse_events', %s)",
                    (json.dumps({"type": "alert", "project_id": project_id, "count": len(transitions)}),),
                )
        return fired

    async def run_evaluators(self) -> int:
        total = 0
        for project_id in await self.projects():
            try:
                reports = await run_all_scheduled(self.db, self.settings, project_id)
                total += sum(r.get("judged", 0) for r in reports)
            except Exception:
                log.warning("scheduled evaluation failed for %s", project_id, exc_info=True)
        return total

    async def refresh_rollups(self) -> int:
        """Keep the trailing minute rollups current so long-range dashboards stay fast."""
        from .rollups import refresh_recent

        try:
            result = await refresh_recent(self.db, self.settings)
            return result.rows
        except Exception:
            log.warning("rollup refresh failed", exc_info=True)
            return 0

    async def embed_backfill(self) -> int:
        """Index recent spans so semantic search stays useful as data arrives."""
        if not self.settings.embedding_backfill_enabled:
            return 0
        from .search import backfill_all_projects

        total = 0
        try:
            for project_id, outcome in await backfill_all_projects(
                self.db, self.settings, limit_per_project=self.settings.embedding_backfill_batch
            ):
                total += outcome.embedded
                if outcome.error:
                    log.debug("embedding backfill skipped for %s: %s", project_id, outcome.error)
        except Exception:
            log.warning("embedding backfill failed", exc_info=True)
        return total

    async def apply_retention(self) -> int:
        """Export cold partitions to Parquet, verify them, then drop them."""
        from .retention import run_retention

        results = await run_retention(self.db, self.settings)
        for result in results:
            if result.error:
                log.warning("retention failed for %s: %s", result.partition, result.error)
            else:
                log.info(
                    "retention exported %s rows=%s writer=%s dropped=%s",
                    result.partition,
                    result.rows,
                    result.writer,
                    result.dropped,
                )
        return sum(1 for r in results if r.dropped)

    async def run(self) -> None:
        await self.db.open()
        log.info("worker %s started", self.name)
        await self.ensure_partitions()
        last_partition = last_retention = 0.0
        while not self._stop.is_set():
            self.ticks += 1
            try:
                fired = await self.evaluate_alerts()
                scored = await self.run_evaluators()
                indexed = await self.embed_backfill()
                rolled = await self.refresh_rollups()
                now = asyncio.get_running_loop().time()
                if now - last_partition > 3600:
                    await self.ensure_partitions()
                    last_partition = now
                if now - last_retention > 6 * 3600:
                    await self.apply_retention()
                    last_retention = now
                if fired or scored or indexed or rolled:
                    log.info(
                        "tick %s: %s alert transitions, %s scores, %s spans indexed, %s rollup rows",
                        self.ticks,
                        fired,
                        scored,
                        indexed,
                        rolled,
                    )
            except Exception as exc:
                self.last_error = str(exc)[:300]
                log.exception("worker tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.alert_eval_interval_s)
        await self.db.close()
        log.info("worker stopped")

    def stop(self) -> None:
        self._stop.set()


async def _main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    worker = Worker()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, worker.stop)
    await worker.run()


def run() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    run()
