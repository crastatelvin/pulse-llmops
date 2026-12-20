# Scaling

What is implemented, what was measured, and the exact conditions under which this stops being the
right architecture. Written so a future engineer does not have to rediscover it.

---

## 1. What a dashboard query costs

Every dashboard number is an aggregation over a time window. Two ways to answer it:

| path | cost | exactness |
|---|---|---|
| scan `spans` for the window | **O(rows)** — 115 k rows for 24 h, 972 k for 7 d | counts and percentiles exact |
| read `metric_rollups_1m` | **O(minutes)** — 60,877 rows for 8 days, 14.6 MB total | counts/sums exact, percentiles approximate (flagged) |

`metric_rollups_1m` stores one row per `(project, minute, model, provider, environment)` with
`count`, `error_count`, `p50/p95/p99`, token sums, cost and `ttft_p95`. The worker refreshes the
trailing window every tick; `POST /v1/metrics/rollups/refresh` backfills on demand.

The switch is automatic and visible: windows longer than `PULSE_ROLLUP_THRESHOLD_HOURS` (default 24)
read rollups, and the response says so —

```json
{ "source": "rollups", "approximate_percentiles": true }
```

### Measured (972,443 spans, 6 cores, no cache in front)

| query | raw spans | rollups | change |
|---|---|---|---|
| `summary` (7 d) | 1,168 ms | **261 ms** | 4.5× faster |
| `timeseries` hourly (7 d) | 1,602 ms | **259 ms** | 6.2× faster |
| `breakdown` by model (7 d) | 1,060 ms | **67 ms** | 15.8× faster |

Over HTTP, `summary` for **7 days** (972 k spans, rollups) takes **268 ms p50 / 288 ms p95** — the same
latency as the raw 24-hour query (249 ms p50) with **8.4× the data**.

**Percentiles are an approximation.** Each minute stores its own p50/p95/p99; a range combines them as a
span-count-weighted mean. On the seeded data that was 1,891 ms versus 2,053 ms exact — about 8% low, and
the response marks itself approximate so the UI can say so. If you need exact percentiles over long
ranges, ask for a window under the threshold; the raw path is used and the flag is `false`.

---

## 2. Read/write separation

Analytics must never compete with ingest for the primary's IOPS.

```bash
PULSE_DATABASE_URL=postgresql://user@primary/pulse
PULSE_DATABASE_READ_URL=postgresql://user@replica/pulse   # optional
```

When set, the metrics repository reads through a second pool; ingest, evaluations, alerts and jobs keep
using the primary. With no replica configured the read pool *is* the primary, so behaviour is unchanged.

---

## 3. Ingest

- Batched writes (250 spans or 50 ms), one transaction per batch.
- Idempotent by unique index `(project_id, trace_id, span_id, start_time)` — retries and duplicate
  deliveries converge.
- Bounded queue with `429 + Retry-After` instead of silent loss; `pulse_ingest_dropped_total` exposes it.
- Trace/session rollups are rebuilt from spans with `ON CONFLICT DO UPDATE`, so out-of-order batches are safe.
- Measured with `scripts/loadtest.py`, which verifies against the database rather than trusting 202s:

| client shape | throughput | lost | throttled |
|---|---|---|---|
| 16 concurrent × 50 per batch | **2,241 spans/s** | 0 | 0 |
| 16 concurrent × 100 per batch | 678 spans/s | 0 | 16 batches |
| 32 concurrent × 100 per batch | ~400 spans/s | 0 | 50 batches |

  `COPY`-based loading of the synthetic benchmark dataset runs at ~12,000 rows/s, but that is a bulk load, not the
  request path — the two numbers are not comparable and the HTTP one is the honest ceiling.

- The ceiling is one **single writer on one event loop**: each 250-row write costs enough CPU (JSON
  adaptation for 30 columns) to dominate the loop, so request latency rises as the queue drains. Larger
  client batches make it *worse* (100-span batches halved throughput versus 50), because each request
  carries more work into the same loop.
- Backpressure works: over capacity the queue returns `429 + Retry-After`, and `submit()` is
  **all-or-nothing**, so a caller that sees a 429 knows none of that batch was accepted.
- To go past ~2.2k spans/s today: run multiple API workers (fan-out is `LISTEN/NOTIFY`, so this is
  correct), or move the writer into its own process with a queue between them. Both are capacity work,
  not redesign.

---

## 4. Storage lifecycle

- Daily partitions (`spans_YYYYMMDD`), pre-created ±7 days, maintained hourly by the worker.
- Cold partitions are exported to Parquet, **read back and verified**, then dropped (`docs/PLAN.md` §8,
  `pulse_api/retention.py`). `spans_default` is exported but never dropped.
- If retention matters more than replay, drop the export and keep the partitions: it is one config flag.

---

## 5. When this architecture stops working

The honest triggers, in the order they will bite:

1. **> ~10⁸ spans retained** — partition count and index maintenance start to dominate vacuum and
   planning time. Symptom: `pg_stat_user_tables` shows growing dead tuples and query plans get slower
   even for bounded windows.
2. **Sustained > ~10⁴ spans/s** — a single primary's WAL and IOPS are the ceiling. Symptom: ingest
   latency p95 climbs while the queue depth grows monotonically.
3. **Analytical queries that cannot be pre-aggregated** — free-form filtering across high-cardinality
   attributes, or p99 by arbitrary group-by combinations. Rollups cover the fixed dimensions
   (model/provider/environment/time); anything else falls back to the row store.

At that point the move is **ClickHouse for observations, Postgres for everything else** — the same shape
Langfuse adopted after outgrowing Postgres alone.

---

## 6. The migration path (if it becomes necessary)

Do not rewrite the API. The repository layer is already the seam.

1. **Dual-write.** In `repo/spans.write_spans`, after the Postgres transaction, enqueue the same batch to
   a ClickHouse writer (async job, bounded queue, drop-and-count on overflow). Rollups stay in Postgres.
2. **Shadow-read.** Point `pulse_api/repo/metrics.py` at ClickHouse behind a flag, compare against
   Postgres for a week with a diff job; keep Postgres authoritative until the numbers agree.
3. **Cut over reads, not writes.** Claims, prompts, alerts, keys and evaluation state stay in Postgres —
   they are transactional and low-volume. Only `spans`/`span_payloads` queries move.
4. **Then cut over ingest**, keeping Postgres as the source of truth for tenant metadata and as the
   rollback path for two release cycles.
5. **Retire the Postgres span partitions** only after the ClickHouse export has been verified by row
   count for the retention window.

What would need to change in code: one writer module, one reader module, a schema DDL for ClickHouse, and
the retention job. Everything above the repository layer — routes, SDKs, UI, MCP — is unaffected.

**Do not do this early.** At the current measured scale (972 k spans, 7-day dashboards under 300 ms p95,
ingest above 2 k spans/s on six cores) ClickHouse would add four services and a second consistency model
to solve a problem that rollups already solve.
