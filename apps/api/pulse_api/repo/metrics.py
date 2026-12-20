"""Metrics queries: aggregate straight from partitioned spans with gap-fill.

At the scales this product targets (≤ ~10M spans) an indexed aggregate over the
requested window is faster and far simpler than maintaining a second copy of the
data. Intervals are chosen so a chart never asks for more than ~1500 points.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..db import Database

INTERVALS: tuple[tuple[float, str, int], ...] = (
    (6 * 3600, "minute", 60),
    (48 * 3600, "minute", 900),
    (14 * 86400, "hour", 3600),
    (365 * 86400, "day", 86400),
)


def choose_interval(start: datetime, end: datetime, requested: str | None = None) -> tuple[str, int]:
    if requested:
        mapping = {
            "1m": ("minute", 60), "5m": ("minute", 300), "15m": ("minute", 900),
            "1h": ("hour", 3600), "6h": ("hour", 21600), "1d": ("day", 86400),
        }
        if requested in mapping:
            return mapping[requested]
    span = (end - start).total_seconds()
    for limit, unit, seconds in INTERVALS:
        if span <= limit:
            return unit, seconds
    return "day", 86400


def default_window(hours: int = 24) -> tuple[datetime, datetime]:
    end = datetime.now(tz=UTC)
    return end - timedelta(hours=hours), end


@dataclass
class MetricWindow:
    project_id: str
    start: datetime
    end: datetime
    model: str | None = None
    provider: str | None = None
    environment: str | None = None
    status: str | None = None

    def where(self, alias: str = "s") -> tuple[str, list[Any]]:
        clauses = [f"{alias}.project_id = %s", f"{alias}.start_time >= %s", f"{alias}.start_time < %s"]
        params: list[Any] = [self.project_id, self.start, self.end]
        for field in ("model", "provider", "environment", "status"):
            value = getattr(self, field)
            if value:
                clauses.append(f"{alias}.{field} = %s")
                params.append(value)
        return " AND ".join(clauses), params


def should_use_rollups(window: "MetricWindow", threshold_hours: int = 24) -> bool:
    """Long ranges read pre-aggregated minutes instead of scanning spans."""
    span_hours = (window.end - window.start).total_seconds() / 3600
    return span_hours > threshold_hours


async def summary(db: Database, project_id: str, window: MetricWindow, use_rollups: bool = False) -> dict[str, Any]:
    if use_rollups:
        from ..rollups import summary_from_rollups

        rolled = await summary_from_rollups(db, project_id, window.start, window.end)
        rolled["trace_count"] = int(
            await db.read_fetchval(
                "SELECT count(*) FROM traces WHERE project_id = %s::uuid AND started_at >= %s AND started_at < %s",
                (project_id, window.start, window.end),
            )
            or 0
        )
        rolled["session_count"] = int(
            await db.read_fetchval(
                "SELECT count(*) FROM sessions WHERE project_id = %s::uuid AND started_at >= %s AND started_at < %s",
                (project_id, window.start, window.end),
            )
            or 0
        )
        rolled["errors"] = await recent_errors(db, project_id, limit=5)
        rolled["window"] = {"from": window.start.isoformat(), "to": window.end.isoformat()}
        return rolled

    where, params = window.where("s")
    sql = f"""
        SELECT count(*)                                                        AS span_count,
               count(*) FILTER (WHERE status = 'error')                        AS error_count,
               coalesce(sum(cost_usd), 0)::float8                              AS cost_usd,
               coalesce(sum(input_tokens), 0)::bigint                          AS input_tokens,
               coalesce(sum(output_tokens), 0)::bigint                         AS output_tokens,
               coalesce(avg(latency_ms) FILTER (WHERE latency_ms IS NOT NULL), 0)::float8 AS avg_latency_ms,
               coalesce(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::float8  AS p50_ms,
               coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)::float8 AS p95_ms,
               coalesce(percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms), 0)::float8 AS p99_ms,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY ttft_ms)
                   FILTER (WHERE ttft_ms IS NOT NULL)                          AS ttft_p95_ms
        FROM spans s
        WHERE {where}
    """
    # Trace/session totals come from their own rollup tables: counting distinct
    # ids over a million spans is the single most expensive part of this query.
    counts_sql = """
        SELECT (SELECT count(*) FROM traces
                 WHERE project_id = %s::uuid AND started_at >= %s AND started_at < %s) AS trace_count,
               (SELECT count(*) FROM sessions
                 WHERE project_id = %s::uuid AND started_at >= %s AND started_at < %s) AS session_count
    """
    row_task = db.fetchone(sql, params)
    counts_task = db.fetchone(
        counts_sql,
        (
            project_id, window.start, window.end,
            project_id, window.start, window.end,
        ),
    )
    row, counts = await asyncio.gather(row_task, counts_task)
    row = dict(row or {})
    row.update(counts or {})
    spans = int(row.get("span_count") or 0)
    errors = int(row.get("error_count") or 0)
    row["error_rate_pct"] = round(errors / spans * 100, 3) if spans else 0.0
    row["p50_ms"] = round(float(row.get("p50_ms") or 0), 1)
    row["p95_ms"] = round(float(row.get("p95_ms") or 0), 1)
    row["p99_ms"] = round(float(row.get("p99_ms") or 0), 1)
    row["avg_latency_ms"] = round(float(row.get("avg_latency_ms") or 0), 1)
    row["ttft_p95_ms"] = round(float(row["ttft_p95_ms"]), 1) if row.get("ttft_p95_ms") else None
    return row


async def timeseries(
    db: Database,
    project_id: str,
    window: MetricWindow,
    interval: str = "hour",
    step_s: int = 3600,
    use_rollups: bool = False,
) -> list[dict[str, Any]]:
    if use_rollups:
        from ..rollups import timeseries_from_rollups

        return await timeseries_from_rollups(db, project_id, window.start, window.end, interval, step_s)

    rows = await db.read_fetch(
        """
        WITH buckets AS (
            SELECT generate_series(
                date_trunc(%s, %s::timestamptz),
                date_trunc(%s, %s::timestamptz),
                (%s || ' seconds')::interval
            ) AS bucket
        ),
        agg AS (
            SELECT date_trunc(%s, s.start_time) AS bucket,
                   count(*)                                        AS span_count,
                   count(*) FILTER (WHERE s.status = 'error')      AS error_count,
                   coalesce(sum(s.cost_usd), 0)::float8            AS cost_usd,
                   coalesce(sum(s.input_tokens + s.output_tokens), 0)::bigint AS tokens,
                   coalesce(avg(s.latency_ms), 0)::float8          AS avg_latency_ms,
                   coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY s.latency_ms), 0)::float8 AS p95_ms,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY s.ttft_ms)
                       FILTER (WHERE s.ttft_ms IS NOT NULL)        AS ttft_p95_ms
            FROM spans s
            WHERE s.project_id = %s AND s.start_time >= %s AND s.start_time < %s
            GROUP BY 1
        )
        SELECT b.bucket,
               coalesce(a.span_count, 0)  AS span_count,
               coalesce(a.error_count, 0) AS error_count,
               coalesce(a.cost_usd, 0)    AS cost_usd,
               coalesce(a.tokens, 0)      AS tokens,
               coalesce(a.avg_latency_ms, 0) AS avg_latency_ms,
               coalesce(a.p95_ms, 0)      AS p95_ms,
               a.ttft_p95_ms
        FROM buckets b LEFT JOIN agg a ON a.bucket = b.bucket
        ORDER BY b.bucket
        """,
        (
            interval, window.start, interval, window.end, str(step_s),
            interval,
            project_id, window.start, window.end,
        ),
    )
    for row in rows:
        row["bucket"] = row["bucket"].isoformat()
        row["cost_usd"] = float(row["cost_usd"] or 0)
        row["error_rate_pct"] = (
            round(row["error_count"] / row["span_count"] * 100, 3) if row["span_count"] else 0.0
        )
    return rows


BREAKDOWN_FIELDS = {
    "model": "coalesce(s.model, '(unknown)')",
    "provider": "coalesce(s.provider, '(unknown)')",
    "kind": "s.kind",
    "user": "coalesce(s.user_id, '(anonymous)')",
    "environment": "coalesce(s.environment, '(default)')",
    "release": "coalesce(s.release, '(unspecified)')",
    "session": "coalesce(s.session_id, '(none)')",
}


async def breakdown(
    db: Database,
    project_id: str,
    window: MetricWindow,
    by: str = "model",
    limit: int = 25,
    use_rollups: bool = False,
) -> list[dict[str, Any]]:
    if use_rollups:
        from ..rollups import breakdown_from_rollups

        rolled = await breakdown_from_rollups(db, project_id, window.start, window.end, by, limit)
        if rolled:
            return rolled
    expr = BREAKDOWN_FIELDS.get(by, BREAKDOWN_FIELDS["model"])
    return await db.read_fetch(
        f"""
        SELECT {expr} AS key,
               count(*)                                   AS span_count,
               count(*) FILTER (WHERE s.status = 'error') AS error_count,
               coalesce(sum(s.cost_usd), 0)::float8       AS cost_usd,
               coalesce(sum(s.input_tokens + s.output_tokens), 0)::bigint AS tokens,
               coalesce(avg(s.latency_ms), 0)::float8     AS avg_latency_ms,
               coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY s.latency_ms), 0)::float8 AS p95_ms
        FROM spans s
        WHERE s.project_id = %s AND s.start_time >= %s AND s.start_time < %s
        GROUP BY 1
        ORDER BY cost_usd DESC, span_count DESC
        LIMIT %s
        """,
        (project_id, window.start, window.end, limit),
    )


async def cost_pareto(db: Database, project_id: str, window: MetricWindow) -> dict[str, Any]:
    rows = await breakdown(db, project_id, window, by="model", limit=50)
    total = sum(float(r["cost_usd"] or 0) for r in rows)
    running = 0.0
    for row in rows:
        running += float(row["cost_usd"] or 0)
        row["share_pct"] = round(float(row["cost_usd"]) / total * 100, 2) if total else 0.0
        row["cumulative_pct"] = round(running / total * 100, 2) if total else 0.0
    return {"total_cost_usd": round(total, 6), "items": rows}


async def recent_errors(db: Database, project_id: str, limit: int = 10) -> list[dict[str, Any]]:
    return await db.read_fetch(
        """SELECT span_id, trace_id::text AS trace_id, name, model, error_type, error_message,
                  start_time
           FROM spans s
           WHERE s.project_id = %s AND s.status = 'error'
           ORDER BY s.start_time DESC LIMIT %s""",
        (project_id, limit),
    )


async def throughput(db: Database, project_id: str, minutes: int = 60) -> list[dict[str, Any]]:
    start, end = default_window(minutes / 60)
    return await timeseries(
        db, project_id, MetricWindow(project_id, start, end), interval="minute", step_s=60
    )

