"""Minute rollups: the reason this does not need ClickHouse yet.

Dashboard queries are aggregations over a time window. Answering them by
scanning ``spans`` costs O(rows); answering them from pre-aggregated minutes
costs O(buckets) — 1,440 rows per day per model and provider instead of millions.

What is exact and what is not, stated plainly:

* **counts, error counts, token sums, cost sums** — exact (they are additive),
* **percentiles** — an approximation: each minute stores its own p50/p95/p99 and
  a range combines them as a span-count-weighted mean. For a monitoring
  dashboard that is a bounded, useful approximation, so every response that uses
  it carries ``approximate_percentiles: true`` and the UI can say so.

Rollups are refreshed by the worker every tick for the recent window (idempotent
upserts), and on demand for backfill via ``POST /v1/metrics/rollups/refresh``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .db import Database

log = logging.getLogger("pulse.rollups")

REFRESH_SQL = """
INSERT INTO metric_rollups_1m (
    project_id, bucket, model, provider, environment,
    span_count, error_count, p50_ms, p95_ms, p99_ms,
    input_tokens, output_tokens, cost_usd, ttft_p95_ms
)
SELECT s.project_id,
       date_trunc('minute', s.start_time) AS bucket,
       coalesce(s.model, '')       AS model,
       coalesce(s.provider, '')    AS provider,
       coalesce(s.environment, '') AS environment,
       count(*)                                                    AS span_count,
       count(*) FILTER (WHERE s.status = 'error')                  AS error_count,
       coalesce(percentile_cont(0.5)  WITHIN GROUP (ORDER BY s.latency_ms), 0) AS p50_ms,
       coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY s.latency_ms), 0) AS p95_ms,
       coalesce(percentile_cont(0.99) WITHIN GROUP (ORDER BY s.latency_ms), 0) AS p99_ms,
       coalesce(sum(s.input_tokens), 0)                            AS input_tokens,
       coalesce(sum(s.output_tokens), 0)                           AS output_tokens,
       coalesce(sum(s.cost_usd), 0)                                AS cost_usd,
       coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY s.ttft_ms)
                FILTER (WHERE s.ttft_ms IS NOT NULL), 0)           AS ttft_p95_ms
FROM spans s
WHERE s.start_time >= %s AND s.start_time < %s
GROUP BY 1, 2, 3, 4, 5
ON CONFLICT (project_id, bucket, model, provider, environment) DO UPDATE SET
    span_count    = EXCLUDED.span_count,
    error_count   = EXCLUDED.error_count,
    p50_ms        = EXCLUDED.p50_ms,
    p95_ms        = EXCLUDED.p95_ms,
    p99_ms        = EXCLUDED.p99_ms,
    input_tokens  = EXCLUDED.input_tokens,
    output_tokens = EXCLUDED.output_tokens,
    cost_usd      = EXCLUDED.cost_usd,
    ttft_p95_ms   = EXCLUDED.ttft_p95_ms
"""

MARK_SQL = """
INSERT INTO rollup_state (project_id, covered_to)
VALUES (%s::uuid, %s)
ON CONFLICT (project_id) DO UPDATE SET covered_to = GREATEST(rollup_state.covered_to, EXCLUDED.covered_to)
"""

# Weighted-mean percentile: each minute contributes its own percentile weighted by
# how many spans produced it. Additive metrics are summed exactly instead.
WEIGHTED = """
    count(*)                                            AS groups,
    sum(span_count)                                     AS span_count,
    sum(error_count)                                    AS error_count,
    sum(input_tokens)                                   AS input_tokens,
    sum(output_tokens)                                  AS output_tokens,
    sum(cost_usd)::float8                               AS cost_usd,
    coalesce(sum(p50_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS p50_ms,
    coalesce(sum(p95_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS p95_ms,
    coalesce(sum(p99_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS p99_ms,
    coalesce(sum(ttft_p95_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS ttft_p95_ms
"""


@dataclass
class RollupRefresh:
    start: datetime
    end: datetime
    rows: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "from": self.start.isoformat(),
            "to": self.end.isoformat(),
            "rollup_rows": self.rows,
        }


async def refresh(db: Database, start: datetime, end: datetime) -> RollupRefresh:
    """Recompute every minute bucket in ``[start, end)``. Idempotent."""
    await db.execute(REFRESH_SQL, (start, end))
    rows = int(
        await db.fetchval(
            """SELECT count(*) FROM metric_rollups_1m
               WHERE bucket >= date_trunc('minute', %s::timestamptz)
                 AND bucket < %s""",
            (start, end),
        )
        or 0
    )
    return RollupRefresh(start=start, end=end, rows=rows)


async def refresh_recent(db: Database, settings: Settings, minutes: int | None = None) -> RollupRefresh:
    """Refresh the trailing window (what the worker does every tick)."""
    minutes = minutes or settings.rollup_refresh_minutes
    end = datetime.now(tz=UTC) + timedelta(minutes=1)
    start = end - timedelta(minutes=minutes)
    return await refresh(db, start, end)


async def coverage(db: Database, project_id: str) -> datetime | None:
    return await db.fetchval(
        "SELECT covered_to FROM rollup_state WHERE project_id = %s::uuid", (project_id,)
    )


async def mark_covered(db: Database, project_id: str, covered_to: datetime) -> None:
    await db.execute(MARK_SQL, (project_id, covered_to))


async def has_coverage(db: Database, project_id: str, start: datetime) -> bool:
    """Are rollups complete for the whole requested range?"""
    row = await db.fetchone(
        """SELECT min(bucket) AS first_bucket FROM metric_rollups_1m WHERE project_id = %s::uuid LIMIT 1""",
        (project_id,),
    )
    first = (row or {}).get("first_bucket")
    return bool(first and first <= start)


async def summary_from_rollups(
    db: Database, project_id: str, start: datetime, end: datetime
) -> dict[str, Any]:
    row = await db.fetchone(
        f"""
        SELECT {WEIGHTED}
        FROM metric_rollups_1m
        WHERE project_id = %s::uuid AND bucket >= date_trunc('minute', %s::timestamptz)
          AND bucket < %s
        """,
        (project_id, start, end),
    ) or {}
    spans = int(row.get("span_count") or 0)
    errors = int(row.get("error_count") or 0)
    return {
        "span_count": spans,
        "error_count": errors,
        "error_rate_pct": round(errors / spans * 100, 3) if spans else 0.0,
        "input_tokens": int(row.get("input_tokens") or 0),
        "output_tokens": int(row.get("output_tokens") or 0),
        "cost_usd": float(row.get("cost_usd") or 0),
        "avg_latency_ms": round(float(row.get("p50_ms") or 0), 1),
        "p50_ms": round(float(row.get("p50_ms") or 0), 1),
        "p95_ms": round(float(row.get("p95_ms") or 0), 1),
        "p99_ms": round(float(row.get("p99_ms") or 0), 1),
        "ttft_p95_ms": round(float(row["ttft_p95_ms"]), 1) if row.get("ttft_p95_ms") else None,
        "rollup_buckets": int(row.get("groups") or 0),
        "approximate_percentiles": True,
    }


async def timeseries_from_rollups(
    db: Database, project_id: str, start: datetime, end: datetime, interval: str, step_s: int
) -> list[dict[str, Any]]:
    """Re-aggregate minute rollups into the requested interval, gap-filled."""
    rows = await db.fetch(
        """
        WITH buckets AS (
            SELECT generate_series(
                date_trunc(%s, %s::timestamptz),
                date_trunc(%s, %s::timestamptz),
                (%s || ' seconds')::interval
            ) AS bucket
        ),
        agg AS (
            SELECT date_trunc(%s, bucket) AS bucket,
                   sum(span_count)        AS span_count,
                   sum(error_count)       AS error_count,
                   sum(cost_usd)::float8  AS cost_usd,
                   sum(input_tokens + output_tokens) AS tokens,
                   coalesce(sum(p50_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS avg_latency_ms,
                   coalesce(sum(p95_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS p95_ms,
                   coalesce(sum(ttft_p95_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS ttft_p95_ms
            FROM metric_rollups_1m
            WHERE project_id = %s::uuid AND bucket >= %s AND bucket < %s
            GROUP BY 1
        )
        SELECT b.bucket,
               coalesce(a.span_count, 0)      AS span_count,
               coalesce(a.error_count, 0)     AS error_count,
               coalesce(a.cost_usd, 0)        AS cost_usd,
               coalesce(a.tokens, 0)          AS tokens,
               coalesce(a.avg_latency_ms, 0)  AS avg_latency_ms,
               coalesce(a.p95_ms, 0)          AS p95_ms,
               a.ttft_p95_ms
        FROM buckets b LEFT JOIN agg a ON a.bucket = b.bucket
        ORDER BY b.bucket
        """,
        (interval, start, interval, end, str(step_s), interval, project_id, start, end),
    )
    for row in rows:
        row["bucket"] = row["bucket"].isoformat()
        row["cost_usd"] = float(row["cost_usd"] or 0)
        row["error_rate_pct"] = (
            round(row["error_count"] / row["span_count"] * 100, 3) if row["span_count"] else 0.0
        )
    return rows


async def breakdown_from_rollups(
    db: Database, project_id: str, start: datetime, end: datetime, by: str, limit: int = 25
) -> list[dict[str, Any]]:
    column = {"model": "model", "provider": "provider", "environment": "environment"}.get(by)
    if column is None:
        return []
    return await db.fetch(
        f"""
        SELECT nullif({column}, '') AS key,
               sum(span_count)  AS span_count,
               sum(error_count) AS error_count,
               sum(cost_usd)::float8 AS cost_usd,
               sum(input_tokens + output_tokens) AS tokens,
               coalesce(sum(p95_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS p95_ms,
               coalesce(sum(p50_ms * span_count) / nullif(sum(span_count), 0), 0)::float8 AS avg_latency_ms
        FROM metric_rollups_1m
        WHERE project_id = %s::uuid AND bucket >= date_trunc('minute', %s::timestamptz) AND bucket < %s
        GROUP BY 1
        ORDER BY cost_usd DESC, span_count DESC
        LIMIT %s
        """,
        (project_id, start, end, limit),
    )
