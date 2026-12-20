"""Background worker: partitions, alert evaluation, scheduled evals, retention.

Runs as its own process (``pulse-worker``). It shares nothing with the API
except Postgres, which is what lets the API stay a stateless request/response
box and the worker own anything periodic.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
from datetime import UTC, datetime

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
                    (
                        '{"type":"alert","project_id":"%s","count":%d}'
                        % (project_id, len(transitions)),
                    ),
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

    async def apply_retention(self) -> int:
        """Drop partitions older than each project's retention window."""
        dropped = 0
        try:
            rows = await self.db.fetch(
                """SELECT c.relname AS partition FROM pg_class c
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = current_schema() AND c.relname ~ '^spans_[0-9]{8}$'"""
            )
            oldest_retention = await self.db.fetchval(
                "SELECT coalesce(min(retention_days), 30) FROM projects"
            )
            cutoff = datetime.now(tz=UTC).date().toordinal() - int(oldest_retention or 30)
            for row in rows:
                name = row["partition"]
                stamp = name.split("_")[1]
                try:
                    day = datetime.strptime(stamp, "%Y%m%d").date()
                except ValueError:
                    continue
                if day.toordinal() < cutoff:
                    await self.db.execute(f"DROP TABLE IF EXISTS {name}")
                    dropped += 1
                    log.info("dropped partition %s", name)
        except Exception:
            log.warning("retention pass failed", exc_info=True)
        return dropped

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
                now = asyncio.get_running_loop().time()
                if now - last_partition > 3600:
                    await self.ensure_partitions()
                    last_partition = now
                if now - last_retention > 6 * 3600:
                    await self.apply_retention()
                    last_retention = now
                if fired or scored:
                    log.info("tick %s: %s alert transitions, %s scores", self.ticks, fired, scored)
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
