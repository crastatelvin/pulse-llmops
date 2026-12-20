"""Async PostgreSQL access.

One pool per process. SQL lives in :mod:`pulse_api.repo`, never here and never in
route modules — this file is only the plumbing.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .config import Settings

log = logging.getLogger("pulse.db")


class Database:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: AsyncConnectionPool | None = None
        self._read_pool: AsyncConnectionPool | None = None

    # -- lifecycle ----------------------------------------------------------
    async def open(self) -> None:
        if self._pool is not None:
            return
        opts = f"-c statement_timeout={self._settings.db_statement_timeout_ms}"
        self._pool = AsyncConnectionPool(
            conninfo=self._settings.dsn,
            min_size=self._settings.db_pool_min,
            max_size=self._settings.db_pool_max,
            kwargs={"row_factory": dict_row, "autocommit": True, "options": opts},
            open=False,
            name="pulse",
        )
        await self._pool.open(wait=True, timeout=15)
        # Analytics can be served by a replica: dashboards are read-heavy and must
        # never compete with ingest for the primary's IOPS.
        if self._settings.database_read_url and self._settings.database_read_url != self._settings.database_url:
            self._read_pool = AsyncConnectionPool(
                conninfo=self._settings.database_read_url,
                min_size=1,
                max_size=max(2, self._settings.db_pool_max // 2),
                kwargs={"row_factory": dict_row, "autocommit": True, "options": opts},
                open=False,
                name="pulse-read",
            )
            await self._read_pool.open(wait=True, timeout=15)
            log.info("read replica pool ready")
        log.info("database pool ready (min=%s max=%s)", self._settings.db_pool_min, self._settings.db_pool_max)

    async def close(self) -> None:
        if self._read_pool is not None:
            await self._read_pool.close()
            self._read_pool = None
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def read_pool(self) -> AsyncConnectionPool:
        """Replica when configured, primary otherwise."""
        return self._read_pool or self.pool

    @property
    def has_replica(self) -> bool:
        return self._read_pool is not None

    async def read_fetch(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> list[dict]:
        async with self.read_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchall() or []

    async def read_fetchone(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> dict | None:
        async with self.read_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchone()

    async def read_fetchval(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> Any:
        async with self.read_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                row = await cur.fetchone()
                return next(iter(row.values())) if row else None

    @property
    def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            raise RuntimeError("database pool is not open")
        return self._pool

    # -- primitives ---------------------------------------------------------
    @asynccontextmanager
    async def connection(self) -> AsyncIterator[psycopg.AsyncConnection]:
        async with self.pool.connection() as conn:
            yield conn

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[psycopg.AsyncCursor]:
        async with self.pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                yield cur

    async def fetch(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> list[dict]:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchall() or []

    async def fetchone(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> dict | None:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchone()

    async def fetchval(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> Any:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                row = await cur.fetchone()
                return next(iter(row.values())) if row else None

    async def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] | None = None) -> int:
        async with self.pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return cur.rowcount

    # -- health -------------------------------------------------------------
    async def ping(self) -> dict[str, Any]:
        row = await self.fetchone(
            """SELECT now() AS now,
                      (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS conns,
                      to_regclass('public.spans') IS NOT NULL AS migrated"""
        )
        return row or {}

    async def queue_depth(self) -> int:
        val = await self.fetchval(
            "SELECT count(*) FROM job_queue WHERE state = 'pending'"
        )
        return int(val or 0)


_db: Database | None = None


def init_database(settings: Settings) -> Database:
    global _db
    _db = Database(settings)
    return _db


def get_db() -> Database:
    if _db is None:
        raise RuntimeError("database not initialised")
    return _db
