# Architecture decision records

Every entry states the decision, the alternatives that were rejected, and what would make us revisit it.
Anything not listed here was small enough not to need a record.

---

## ADR-001 — PostgreSQL is the entire storage tier

**Decision.** One PostgreSQL 18 database holds spans (hour-partitioned), payloads (separate table), rollups,
scores, prompts, alert state, tenancy and the job queue. No ClickHouse, no Redis, no broker.

**Why.** The workload here is 10⁵–10⁷ spans. Partitions + BRIN on `start_time` + narrow indexed columns +
pre-aggregated rollups keep p95 under 250 ms at 1M rows. Adding four more services to reach that would be
architecture theatre, and this machine has no Docker to run them in.

**Rejected.** ClickHouse (the right answer at ~10⁸ rows, wrong answer here and unverifiable offline);
SQLite (no concurrent writers, no partitioning, no `pgvector`, no `LISTEN/NOTIFY`).

**Update (post-benchmark).** The first version of this ADR only claimed one Postgres would hold. Two
things now make it hold at scale, and both were measured rather than assumed:

1. **Minute rollups.** Long-range dashboards read `metric_rollups_1m` instead of `spans`: on 972 k spans
   a 7-day summary went from 1,168 ms to 261 ms, and `breakdown` from 1,060 ms to 67 ms. Counts stay
   exact; percentiles become a weighted approximation and every response using them says
   `approximate_percentiles: true`.
2. **Read/write separation.** `PULSE_DATABASE_READ_URL` sends analytics to a replica so dashboards never
   compete with ingest for IOPS. With no replica the read pool is the primary.

**Revisit when** any of these becomes true: more than ~10^8 retained spans, sustained more than ~10^4
spans/s, or analytical queries that cannot be pre-aggregated (arbitrary high-cardinality group-bys). The
migration path — dual write, shadow read, cut over reads then writes, retire partitions after
verification — is in [`../SCALING.md`](../SCALING.md).

---

## ADR-002 — Fat payloads live in their own table

**Decision.** `spans` carries only narrow, indexable columns. Message bodies, tool arguments and raw
attributes live in `span_payloads`, read only by the span detail endpoint and the judge worker.

**Why.** Langfuse's own engineering account of moving off Postgres names the cause precisely: dashboards
scanning millions of rows *with large blobs*. Separating them means an aggregation query never touches a
megabyte of prompt text.

---

## ADR-003 — OTLP is the integration surface; the native batch API is a convenience

**Decision.** `POST /v1/traces` accepts OTLP/HTTP in both protobuf and JSON, with partial-success semantics.
`POST /v1/ingest` exists for SDKs and scripts that do not want a protobuf dependency.

**Why.** The OpenTelemetry GenAI conventions are the only durable, vendor-neutral way to receive LLM
telemetry. Pinning to them means users can switch or add backends without re-instrumenting.

**Consequence.** semconv is still `Development` (v0.1.0, 2026-11-21). Every attribute alias lives in exactly
one module (`otlp/mapper.py`), accepts the current names, the pre-1.42 names and OpenInference's, and is
covered by golden fixtures. A rename is a one-file change with a test.

---

## ADR-004 — Raw SQL in a repository layer, no ORM

**Decision.** psycopg 3 async pool; all SQL lives in `pulse_api/repo/*`; migrations are numbered `.sql` files
applied by a 120-line idempotent migrator.

**Why.** The performance claims depend on specific plans (partition pruning, keyset pagination, `percentile_cont`
inside a `generate_series` join). An ORM would hide exactly the layer we need to tune, and Alembic would pull
SQLAlchemy back in for no benefit.

---

## ADR-005 — SSE with `LISTEN/NOTIFY`, not WebSockets

**Decision.** `GET /v1/stream` is an authenticated SSE endpoint; cross-process fan-out uses Postgres
`NOTIFY`; replay uses `Last-Event-ID` against a bounded in-process ring buffer.

**Why.** WebSockets bypass HTTP middleware, which is precisely how v1 ended up with an unauthenticated
`/ws` leaking prompts. SSE is a normal authenticated request, survives proxies, and reconnects automatically.
`NOTIFY` fixes the other v1 bug: broadcasts only reached sockets held by the worker that served the request.

**Cost.** Replay is best-effort across processes; a client that reconnects to a *different* worker gets a
fresh stream rather than a full replay. Documented, not hidden.

---

## ADR-006 — uPlot for time series

**Decision.** uPlot (Canvas 2D) for every time-series panel, with server-side aggregation and index-based x
values rendered from the data's own ISO timestamps.

**Why.** SVG-per-point is the wrong instrument: Recharts degrades around 8k points, while uPlot draws 166k
points in ~25 ms at a fraction of the memory. Index-based x removes an entire class of timezone/axis bugs.

---

## ADR-007 — No fabricated model, ever

**Decision.** PULSE ships no mock/fake provider. Resolution finds a real provider — a configured cloud
credential, or a local runtime probed on localhost. If neither exists, every model-dependent endpoint returns
`503` with the exact setup options, and the UI shows "no provider connected" instead of a plausible answer.

**Why.** An earlier version shipped a deterministic "mock" provider so the product could be demonstrated with
no credentials. Two things were wrong with it. First, a fabricated completion is indistinguishable from a real
one at a glance — the worst kind of demo data, because the whole product is about trusting the numbers. Second,
it hid a real failure mode: with the mock in place, "the model is not configured" never surfaced to an operator.

**Consequence.** The test suite carries its own provider double (`apps/api/tests/fakes.py`), so model-dependent
paths are still covered without shipping a fake. Deterministic evaluators run with no provider at all, because
they are pure functions over telemetry.

## ADR-008 — Evaluations: free checkers, sampled judges, traced judging

**Decision.** Nine deterministic checkers run on demand for free. LLM judges sample deterministically
(`sha256(evaluator_id:span_id) % 10000 < sampling_bp`), pin their model per evaluator, validate a JSON
verdict before storing it, and record their own call as a span linked by `scores.judge_span_id`.

**Why.** Deterministic sampling makes a judge run reproducible and auditable — the same span is always in or
out. Tracing the judge's call means evaluation spend is visible instead of hidden inside product cost.

**Rejected.** DeepEval/Ragas as dependencies: heavy, opinionated, and they would own metrics we cannot
explain line by line.

---

## ADR-009 — Alerts are incidents, with a lifecycle

**Decision.** A rule is `metric + comparator + threshold + window + group_by + min_count + cooldown`. Each
breach upserts one `alert_event` identified by `dedup_key = rule_id|group`. States are `firing → resolved`,
with silence windows and HMAC-SHA256-signed webhook delivery.

**Why.** v1 inserted a row per failing call — 10,000 rows, 10,000 notifications, zero information. An incident
is the unit an on-call human reasons about.

---

## ADR-010 — Tenancy from day one

**Decision.** Projects, memberships with four roles, scoped API keys (`read`/`write`/`ingest`/`admin`) stored
as digests and shown once, short-lived JWTs with membership re-checked per request, durable Postgres-backed
rate limits, and an audit entry on every mutation.

**Why.** Retrofitting tenancy onto a single-tenant schema is a rewrite. Rate limiting in process memory
breaks the moment there is a second worker, which is why the limiter is a table.

---

## ADR-011 — Capture policy and redaction are product features

**Decision.** `capture_mode` is `none | metadata | full` (default `full` locally, and OTel's own default is
`NO_CONTENT`); `pii_policy` is `off | redact | hash`. Redaction runs **before** persistence, recursively, with
depth and size guards, and marks affected rows.

**Why.** Observability tools become accidental PII stores. Making "we store counts only" a first-class,
visible setting is cheaper than a compliance incident — and the UI says when content was not captured instead
of showing an empty pane.
