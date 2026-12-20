#!/usr/bin/env python3
"""Generate synthetic rows **for index benchmarking only**.

These are not application telemetry and are never shipped or shown by default:
the point is to size partitions, BRIN indexes and rollups against a realistic
row count and distribution (several models, a spread of latencies, ~8% errors,
sessions and users). Writes through ``COPY`` straight into the partitioned
table, which is far faster than the HTTP path and unrelated to it.

    python scripts/bench_dataset.py --spans 1000000
    python scripts/bench_dataset.py --spans 1000000 --url postgresql://...
"""

from __future__ import annotations

import argparse
import hashlib
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

DEFAULT_URL = os.environ.get("PULSE_DATABASE_URL", "postgresql://devi@127.0.0.1:55432/pulse_dev")

MODELS = [
    ("groq", "llama-3.1-8b-instant", 0.05, 0.08),
    ("groq", "llama-3.3-70b-versatile", 0.59, 0.79),
    ("openai", "gpt-4o-mini", 0.15, 0.60),
    ("openai", "gpt-4.1-mini", 0.40, 1.60),
    ("anthropic", "claude-3-5-haiku", 0.80, 4.00),
]
KINDS = ["llm"] * 6 + ["tool", "retrieval", "agent"]
NAMES = {
    "llm": "gen_ai.client.inference",
    "tool": "execute_tool.crm_lookup",
    "retrieval": "retrieval.kb_search",
    "agent": "agent.support_workflow",
}
COLUMNS = (
    "project_id, trace_id, span_id, parent_span_id, name, kind, status, start_time, end_time,"
    " latency_ms, provider, model, operation, input_tokens, output_tokens, cost_usd, ttft_ms,"
    " user_id, session_id, environment, release, attributes"
)


def pick_project(conn: psycopg.Connection, requested: str | None) -> str:
    if requested:
        return requested
    with conn.cursor() as cur:
        cur.execute("SELECT id::text FROM projects ORDER BY created_at ASC LIMIT 1")
        row = cur.fetchone()
    if not row:
        raise SystemExit("no project exists yet — start the app and register once, or pass --project")
    return row[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spans", type=int, default=100_000)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--project", default=None)
    parser.add_argument("--days", type=float, default=7.0, help="spread spans over this many days")
    args = parser.parse_args()

    rng = random.Random(7)
    started = time.perf_counter()
    with psycopg.connect(args.url) as conn:
        project = pick_project(conn, args.project)
        now = datetime.now(tz=UTC)
        window = timedelta(days=args.days)
        sessions = [f"sess-{uuid.uuid4().hex[:8]}" for _ in range(max(50, args.spans // 40))]
        users = [f"user-{i}" for i in range(1, 200)]

        def rows():
            for i in range(args.spans):
                provider, model, price_in, price_out = rng.choice(MODELS)
                kind = rng.choice(KINDS)
                trace_id = uuid.uuid4()
                start = now - timedelta(seconds=rng.uniform(0, window.total_seconds()))
                latency = int(max(20, rng.gauss(900, 700)))
                in_tok = rng.randint(80, 2200)
                out_tok = rng.randint(20, 900)
                cost = in_tok / 1e6 * price_in + out_tok / 1e6 * price_out
                status = "error" if rng.random() < 0.08 else "ok"
                yield (
                    project,
                    trace_id,
                    hashlib.sha256(f"{trace_id}:{i}".encode()).hexdigest()[:16],
                    None,
                    NAMES[kind],
                    kind,
                    status,
                    start,
                    start + timedelta(milliseconds=latency),
                    latency,
                    provider if kind == "llm" else None,
                    model if kind == "llm" else None,
                    "chat" if kind == "llm" else kind,
                    in_tok if kind == "llm" else 0,
                    out_tok if kind == "llm" else 0,
                    round(cost, 8) if kind == "llm" else 0,
                    rng.randint(40, 400) if kind == "llm" else None,
                    rng.choice(users),
                    rng.choice(sessions),
                    "production",
                    f"v1.{rng.randint(1, 9)}.0",
                    Jsonb({"pulse.synthetic": "true", "gen_ai.request.model": model}),
                )

        with conn.cursor() as cur:
            with cur.copy(f"COPY spans ({COLUMNS}) FROM STDIN") as copy:
                for row in rows():
                    copy.write_row(row)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO traces (project_id, trace_id, root_name, session_id, user_id, started_at,
                                       ended_at, span_count, error_count, total_cost_usd, total_tokens,
                                       max_latency_ms, environment)
                   SELECT project_id, trace_id, min(name), min(session_id), min(user_id), min(start_time),
                          max(end_time), count(*), count(*) FILTER (WHERE status = 'error'),
                          sum(cost_usd), sum(input_tokens + output_tokens), max(latency_ms), min(environment)
                   FROM spans WHERE project_id = %s::uuid GROUP BY project_id, trace_id
                   ON CONFLICT (project_id, trace_id) DO NOTHING""",
                (project,),
            )
            cur.execute(
                """INSERT INTO sessions (project_id, session_id, user_id, started_at, ended_at,
                                         trace_count, span_count, cost_usd)
                   SELECT project_id, session_id, min(user_id), min(start_time), max(end_time),
                          count(DISTINCT trace_id), count(*), sum(cost_usd)
                   FROM spans WHERE project_id = %s::uuid AND session_id IS NOT NULL
                   GROUP BY project_id, session_id
                   ON CONFLICT (project_id, session_id) DO NOTHING""",
                (project,),
            )
        conn.commit()

    elapsed = time.perf_counter() - started
    rate = args.spans / elapsed if elapsed else 0
    print(f"wrote {args.spans:,} SYNTHETIC rows into project {project} in {elapsed:.1f}s ({rate:,.0f} rows/s)")
    print("these rows exist to size indexes; delete them when the benchmark is done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
