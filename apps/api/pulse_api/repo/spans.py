"""Span persistence and querying — the only module that writes SQL for spans."""

from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb

from ..db import Database
from ..records import SpanRecord

log = logging.getLogger("pulse.repo.spans")

SPAN_COLUMNS = (
    "project_id", "trace_id", "span_id", "parent_span_id", "name", "kind", "status",
    "start_time", "end_time", "latency_ms", "provider", "model", "operation",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "cost_usd", "reported_cost_usd", "ttft_ms", "user_id", "session_id",
    "conversation_id", "environment", "release", "input_hash", "error_type",
    "error_message", "attributes", "ingest_batch",
)

INSERT_SPAN = f"""
INSERT INTO spans ({", ".join(SPAN_COLUMNS)})
VALUES ({", ".join(["%s"] * len(SPAN_COLUMNS))})
ON CONFLICT (project_id, trace_id, span_id, start_time) DO NOTHING
"""

INSERT_PAYLOAD = """
INSERT INTO span_payloads (project_id, span_id, start_time, input, output, tool_args, tool_result, raw, redacted)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (project_id, span_id, start_time) DO NOTHING
"""

REBUILD_TRACES = """
INSERT INTO traces (project_id, trace_id, root_name, session_id, user_id, started_at, ended_at,
                    span_count, error_count, total_cost_usd, total_tokens, max_latency_ms, environment)
SELECT project_id,
       trace_id,
       (array_agg(name ORDER BY start_time ASC))[1],
       (array_agg(session_id ORDER BY start_time ASC) FILTER (WHERE session_id IS NOT NULL))[1],
       (array_agg(user_id ORDER BY start_time ASC) FILTER (WHERE user_id IS NOT NULL))[1],
       min(start_time),
       max(end_time),
       count(*),
       count(*) FILTER (WHERE status = 'error'),
       sum(cost_usd),
       sum(input_tokens + output_tokens),
       coalesce(max(latency_ms), 0),
       (array_agg(environment ORDER BY start_time ASC) FILTER (WHERE environment IS NOT NULL))[1]
FROM spans
WHERE project_id = %s AND trace_id = ANY(%s::uuid[])
GROUP BY project_id, trace_id
ON CONFLICT (project_id, trace_id) DO UPDATE SET
    root_name = EXCLUDED.root_name,
    session_id = COALESCE(EXCLUDED.session_id, traces.session_id),
    user_id = COALESCE(EXCLUDED.user_id, traces.user_id),
    started_at = EXCLUDED.started_at,
    ended_at = GREATEST(COALESCE(traces.ended_at, EXCLUDED.ended_at), EXCLUDED.ended_at),
    span_count = EXCLUDED.span_count,
    error_count = EXCLUDED.error_count,
    total_cost_usd = EXCLUDED.total_cost_usd,
    total_tokens = EXCLUDED.total_tokens,
    max_latency_ms = EXCLUDED.max_latency_ms,
    environment = COALESCE(EXCLUDED.environment, traces.environment)
"""

REBUILD_SESSIONS = """
INSERT INTO sessions (project_id, session_id, user_id, started_at, ended_at, trace_count, span_count, cost_usd)
SELECT project_id,
       session_id,
       (array_agg(user_id ORDER BY start_time ASC) FILTER (WHERE user_id IS NOT NULL))[1],
       min(start_time),
       max(end_time),
       count(DISTINCT trace_id),
       count(*),
       sum(cost_usd)
FROM spans
WHERE project_id = %s AND session_id = ANY(%s::text[])
GROUP BY project_id, session_id
ON CONFLICT (project_id, session_id) DO UPDATE SET
    user_id = COALESCE(EXCLUDED.user_id, sessions.user_id),
    started_at = LEAST(sessions.started_at, EXCLUDED.started_at),
    ended_at = GREATEST(COALESCE(sessions.ended_at, EXCLUDED.ended_at), EXCLUDED.ended_at),
    trace_count = EXCLUDED.trace_count,
    span_count = EXCLUDED.span_count,
    cost_usd = EXCLUDED.cost_usd
"""


def _int(value, default: int = 0) -> int:
    """Coerce to int.

    A single bad value must never abort a 250-span batch — that is how 13,800
    accepted spans were lost once (a text value reached an integer column).
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _batch_uuid(value: str) -> str:
    """Any string becomes a stable uuid; the column is uuid, callers are not."""
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return str(uuid.uuid5(uuid.NAMESPACE_OID, str(value)))


def _row(rec: SpanRecord, batch_id: str) -> tuple:
    return (
        rec.project_id,
        rec.trace_id,
        rec.span_id,
        rec.parent_span_id,
        rec.name,
        rec.kind,
        rec.status,
        rec.start_time,
        rec.end_time,
        _int(rec.latency_ms) if rec.latency_ms is not None else None,
        rec.provider,
        rec.model,
        rec.operation,
        _int(rec.input_tokens),
        _int(rec.output_tokens),
        _int(rec.cache_read_tokens),
        _int(rec.cache_write_tokens),
        _float(rec.cost_usd),
        _float(rec.reported_cost_usd) if rec.reported_cost_usd is not None else None,
        _int(rec.ttft_ms) if rec.ttft_ms is not None else None,
        rec.user_id,
        rec.session_id,
        rec.conversation_id,
        rec.environment,
        rec.release,
        rec.input_hash,
        rec.error_type,
        rec.error_message,
        Jsonb(rec.attributes or {}),
        _batch_uuid(batch_id),
    )


async def write_spans(
    db: Database, batch: list[SpanRecord], batch_id: str
) -> tuple[int, list[dict], list[dict]]:
    """Persist a batch and rebuild the affected trace/session rollups.

    Rollups are *recomputed* from spans (not incremented) so retries, duplicate
    deliveries and out-of-order batches all converge on the same numbers.
    """
    rows = [_row(rec, batch_id) for rec in batch]
    # Only spans that actually captured content get a payload row. With
    # capture_mode=none we must not create empty rows — the detail view would
    # then show an empty payload instead of honestly reporting "not captured".
    payloads = [
        (
            rec.project_id,
            rec.span_id,
            rec.start_time,
            Jsonb(rec.payload.get("input")) if rec.payload and "input" in rec.payload else None,
            Jsonb(rec.payload.get("output")) if rec.payload and "output" in rec.payload else None,
            Jsonb(rec.payload.get("tool_args")) if rec.payload and "tool_args" in rec.payload else None,
            Jsonb(rec.payload.get("tool_result")) if rec.payload and "tool_result" in rec.payload else None,
            Jsonb(rec.payload) if rec.payload else None,
            bool(rec.payload and rec.payload.get("_redaction")),
        )
        for rec in batch
        if rec.payload
    ]

    trace_ids = sorted({rec.trace_id for rec in batch})
    session_ids = sorted({rec.session_id for rec in batch if rec.session_id})
    written = 0
    rejected = 0
    rejected_samples: list[str] = []
    traces: list[dict] = []
    sessions: list[dict] = []

    async with db.pool.connection() as conn, conn.transaction():
        async with conn.cursor() as cur:
            try:
                # A savepoint keeps a failed insert from poisoning the transaction,
                # which is what makes the row-by-row salvage below possible at all.
                async with conn.transaction():
                    await cur.executemany(INSERT_SPAN, rows)
                    written = max(cur.rowcount, 0)
            except Exception as exc:
                # One malformed row aborts the whole statement. Salvage the batch
                # instead of dropping 250 spans, and name what was rejected.
                log.warning("batch insert failed (%s); retrying row by row", str(exc)[:160])
                written = 0
                for row in rows:
                    try:
                        async with conn.transaction():
                            await cur.execute(INSERT_SPAN, row)
                            written += max(cur.rowcount, 0)
                    except Exception as row_error:
                        rejected += 1
                        if len(rejected_samples) < 5:
                            rejected_samples.append(
                                f"{row[2]}: {type(row_error).__name__}: {str(row_error)[:120]}"
                            )
            if payloads:
                await cur.executemany(INSERT_PAYLOAD, payloads)
            if trace_ids:
                await cur.execute(REBUILD_TRACES, (batch[0].project_id, trace_ids))
                await cur.execute(
                    """SELECT trace_id::text, root_name, span_count, error_count,
                              total_cost_usd::float8 AS total_cost_usd, total_tokens,
                              max_latency_ms, session_id, started_at, ended_at
                       FROM traces WHERE project_id = %s AND trace_id = ANY(%s::uuid[])""",
                    (batch[0].project_id, trace_ids),
                )
                traces = list(await cur.fetchall())
            if session_ids:
                await cur.execute(REBUILD_SESSIONS, (batch[0].project_id, session_ids))
                await cur.execute(
                    """SELECT session_id, trace_count, span_count, cost_usd::float8 AS cost_usd
                       FROM sessions WHERE project_id = %s AND session_id = ANY(%s::text[])""",
                    (batch[0].project_id, session_ids),
                )
                sessions = list(await cur.fetchall())
    if rejected:
        log.warning(
            "rejected %s of %s spans in batch %s: %s",
            rejected,
            len(rows),
            batch_id,
            "; ".join(rejected_samples),
        )
    return written, traces, sessions


# ---------------------------------------------------------------------------
# queries
# ---------------------------------------------------------------------------
SORTABLE = {
    "start_time": "start_time",
    "latency_ms": "latency_ms",
    "cost_usd": "cost_usd",
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "name": "name",
}

SPAN_FIELDS = """
    s.span_id, s.trace_id::text AS trace_id, s.parent_span_id, s.name, s.kind, s.status,
    s.start_time, s.end_time, s.latency_ms, s.provider, s.model, s.operation,
    s.input_tokens, s.output_tokens, s.cache_read_tokens, s.cache_write_tokens,
    s.cost_usd::float8 AS cost_usd, s.ttft_ms, s.user_id, s.session_id,
    s.conversation_id, s.environment, s.release, s.error_type, s.error_message,
    s.attributes, s.received_at
"""


def encode_cursor(row: dict) -> str:
    raw = json.dumps(
        {"t": row["start_time"].isoformat() if isinstance(row["start_time"], datetime) else str(row["start_time"]),
         "i": str(row["span_id"])},
        separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str | None) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return str(data["t"]), str(data["i"])
    except Exception:
        return None


def build_filters(project_id: str, f: Any) -> tuple[str, list[Any]]:
    """Build a WHERE clause from the shared filter DSL object."""
    clauses = ["s.project_id = %s"]
    params: list[Any] = [project_id]

    if getattr(f, "start", None):
        clauses.append("s.start_time >= %s")
        params.append(f.start)
    if getattr(f, "end", None):
        clauses.append("s.start_time < %s")
        params.append(f.end)
    for field in ("model", "provider", "status", "kind", "session_id", "user_id", "environment", "release"):
        value = getattr(f, field, None)
        if value:
            clauses.append(f"s.{field} = %s")
            params.append(value)
    if getattr(f, "trace_id", None):
        clauses.append("s.trace_id = %s::uuid")
        params.append(f.trace_id)
    if getattr(f, "name", None):
        clauses.append("s.name ILIKE %s")
        params.append(f"%{f.name}%")
    if getattr(f, "q", None):
        clauses.append("(s.name ILIKE %s OR s.error_message ILIKE %s OR s.model ILIKE %s)")
        like = f"%{f.q}%"
        params.extend([like, like, like])
    if getattr(f, "min_cost", None) is not None:
        clauses.append("s.cost_usd >= %s")
        params.append(f.min_cost)
    if getattr(f, "max_cost", None) is not None:
        clauses.append("s.cost_usd <= %s")
        params.append(f.max_cost)
    if getattr(f, "min_latency", None) is not None:
        clauses.append("s.latency_ms >= %s")
        params.append(f.min_latency)
    if getattr(f, "max_latency", None) is not None:
        clauses.append("s.latency_ms <= %s")
        params.append(f.max_latency)
    if getattr(f, "has_error", None):
        clauses.append("s.status = 'error'")
    for pair in getattr(f, "attr", None) or []:
        if ":" in pair:
            key, _, value = pair.partition(":")
            clauses.append("s.attributes ->> %s = %s")
            params.extend([key, value])
    return " AND ".join(clauses), params


async def search_spans(
    db: Database,
    project_id: str,
    filters: Any,
    limit: int = 50,
    cursor: str | None = None,
    sort: str = "-start_time",
) -> dict[str, Any]:
    desc = sort.startswith("-")
    column = SORTABLE.get(sort.lstrip("-"), "start_time")
    direction = "DESC" if desc else "ASC"
    where, params = build_filters(project_id, filters)

    keyset = decode_cursor(cursor)
    if keyset:
        ts, sid = keyset
        op = "<" if desc else ">"
        if column == "start_time":
            where += f" AND (s.start_time, s.span_id) {op} (%s::timestamptz, %s)"
        else:
            where += f" AND ((s.{column}, s.start_time) {op} (%s, %s::timestamptz))"
        params.extend([ts, sid])

    sql = f"""
        SELECT {SPAN_FIELDS}
        FROM spans s
        WHERE {where}
        ORDER BY s.{column} {direction}, s.span_id {direction}
        LIMIT %s
    """
    params.append(limit + 1)
    rows = await db.fetch(sql, params)
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = encode_cursor(rows[-1]) if has_more and rows else None
    return {"items": rows, "next_cursor": next_cursor}


async def get_span(db: Database, project_id: str, span_id: str) -> dict | None:
    return await db.fetchone(
        f"""SELECT {SPAN_FIELDS} FROM spans s
            WHERE s.project_id = %s AND s.span_id = %s
            ORDER BY s.start_time DESC LIMIT 1""",
        (project_id, span_id),
    )


async def get_span_payload(db: Database, project_id: str, span_id: str) -> dict | None:
    return await db.fetchone(
        """SELECT input, output, tool_args, tool_result, raw, redacted
           FROM span_payloads
           WHERE project_id = %s AND span_id = %s
           ORDER BY start_time DESC LIMIT 1""",
        (project_id, span_id),
    )


async def get_trace_spans(db: Database, project_id: str, trace_id: str) -> list[dict]:
    return await db.fetch(
        f"""SELECT {SPAN_FIELDS} FROM spans s
            WHERE s.project_id = %s AND s.trace_id = %s::uuid
            ORDER BY s.start_time ASC, s.latency_ms DESC NULLS LAST""",
        (project_id, trace_id),
    )


async def get_trace(db: Database, project_id: str, trace_id: str) -> dict | None:
    return await db.fetchone(
        """SELECT trace_id::text AS trace_id, root_name, session_id, user_id, started_at, ended_at,
                  span_count, error_count, total_cost_usd::float8 AS total_cost_usd,
                  total_tokens, max_latency_ms, environment, tags
           FROM traces WHERE project_id = %s AND trace_id = %s::uuid""",
        (project_id, trace_id),
    )


async def list_traces(
    db: Database, project_id: str, filters: Any, limit: int = 50, cursor: str | None = None
) -> dict[str, Any]:
    where = ["project_id = %s"]
    params: list[Any] = [project_id]
    if getattr(filters, "start", None):
        where.append("started_at >= %s")
        params.append(filters.start)
    if getattr(filters, "end", None):
        where.append("started_at < %s")
        params.append(filters.end)
    if getattr(filters, "session_id", None):
        where.append("session_id = %s")
        params.append(filters.session_id)
    if getattr(filters, "user_id", None):
        where.append("user_id = %s")
        params.append(filters.user_id)
    if getattr(filters, "q", None):
        where.append("root_name ILIKE %s")
        params.append(f"%{filters.q}%")
    if cursor:
        where.append("started_at < %s::timestamptz")
        params.append(cursor)
    sql = f"""
        SELECT trace_id::text AS trace_id, root_name, session_id, user_id, started_at, ended_at,
               span_count, error_count, total_cost_usd::float8 AS total_cost_usd,
               total_tokens, max_latency_ms, environment
        FROM traces WHERE {' AND '.join(where)}
        ORDER BY started_at DESC LIMIT %s
    """
    params.append(limit + 1)
    rows = await db.fetch(sql, params)
    has_more = len(rows) > limit
    rows = rows[:limit]
    nxt = rows[-1]["started_at"].isoformat() if has_more and rows else None
    return {"items": rows, "next_cursor": nxt}


async def list_sessions(
    db: Database, project_id: str, filters: Any, limit: int = 50
) -> dict[str, Any]:
    where = ["project_id = %s"]
    params: list[Any] = [project_id]
    if getattr(filters, "start", None):
        where.append("started_at >= %s")
        params.append(filters.start)
    if getattr(filters, "user_id", None):
        where.append("user_id = %s")
        params.append(filters.user_id)
    sql = f"""
        SELECT session_id, user_id, started_at, ended_at, trace_count, span_count,
               cost_usd::float8 AS cost_usd
        FROM sessions WHERE {' AND '.join(where)}
        ORDER BY started_at DESC LIMIT %s
    """
    params.append(limit)
    rows = await db.fetch(sql, params)
    return {"items": rows, "next_cursor": None}


async def get_session(db: Database, project_id: str, session_id: str) -> dict | None:
    return await db.fetchone(
        """SELECT session_id, user_id, started_at, ended_at, trace_count, span_count,
                  cost_usd::float8 AS cost_usd
           FROM sessions WHERE project_id = %s AND session_id = %s""",
        (project_id, session_id),
    )
