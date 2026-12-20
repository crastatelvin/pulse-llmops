# PULSE v2 — Rebuild Plan

> Status: **proposal, awaiting approval**
> Author: engineering (agent-assisted)
> Date: 2026-12
> Target: replace the v1 demo (`main@711305c`) with a coherent, working, advanced LLM-observability product.

---

## 0. Honest baseline: what v1 actually is

Measured, not assumed (see prior audit):

| Area | v1 reality |
|---|---|
| Code size | 903 lines Python, 268 lines JS/CSS, 1 page |
| Data model | flat `calls` table, no trace/span/session hierarchy |
| Concurrency | synchronous Groq call inside `async def` → **blocks the whole event loop** |
| Ingest | one bespoke JSON endpoint, no OTel, no batch, no idempotency |
| Realtime | unauth WebSocket, in-process connection list (breaks on >1 worker) |
| Cost | caller-supplied `cost_usd`, example sends `0.0` → cost is fiction |
| Quality scores | regex heuristics ("contains the word *list* → +5") |
| Alerts | per-call rows, no dedup, no resolution, no delivery |
| Security | HTTP API key only; **WS is open**, CORS `*` fallback, no tenants |
| Tests | 1 of 2 tests fails (`no such table: calls`) → **CI red** |
| "Screenshots" | hand-authored SVG mockups, not real captures |
| Deploy | Render `/tmp/pulse.db` (data lost on restart), compose passes build-time env at runtime |

Verdict: a well-packaged README around a ~600-line weekend prototype. The rebuild below is not a patch of that code; it is a new system that keeps only the *idea* (LLM telemetry → operations dashboard) and the brand.

---

## 1. Ground truth: what this machine can and cannot run

This drives every stack decision. Verified on the target box:

| Capability | Status | Consequence |
|---|---|---|
| PostgreSQL **18.7** @ `127.0.0.1:55432`, role `devi` | ✅ live, creatable DBs | **Postgres is the store.** No ClickHouse needed. |
| `vector` (pgvector **0.8.7**), `pg_trgm`, `pgcrypto` | ✅ installable | Semantic trace search + fuzzy search without extra services |
| Docker / Podman | ❌ absent | Everything ships **native** (uv + npm). Compose file kept as optional artifact, never the primary path |
| ClickHouse / Redis | ❌ absent | No OLAP sidecar, no Redis. Fanout via Postgres `LISTEN/NOTIFY`, cache in-process, jobs via Postgres queue (SKIP LOCKED) |
| Python 3.14.10 + `uv` 0.14 | ✅ | `uv` for locked, reproducible envs |
| Node 26.14 + npm 12.2 | ✅ | Vite 8 / React 19.3 toolchain |
| Playwright Chromium (1255/1260 cached) | ✅ | **Real** screenshots + true E2E tests |
| GROQ / OpenAI / Anthropic keys | ❌ none set | **Product must be fully demoable with zero LLM keys** → provider abstraction with a deterministic local provider |
| RAM / cores | 23 GB / 6 | Can load-test ~2–5k events/s ingest on this box |

**Design rule that follows:** the system must be *provably* complete with **no external SaaS, no Docker, no API keys** — and *better* when a key is present.

---

## 2. Research findings that shape the design

### 2.1 The standard is OpenTelemetry GenAI — and it is still moving
- GenAI semconv moved to its own repo (`open-telemetry/semantic-conventions-genai`) and cut its **first standalone release v0.1.0 on 2026-11-21**, depending on core **v1.45.0**. **Every** GenAI span/metric/event is still `Development`. Core v1.42.0 deprecated all `gen_ai.*`. ([1], [2], [3])
- Consequences for us: (a) **ingest OTLP natively** — that is the only durable integration surface; (b) **pin** a semconv version and keep the attribute mapping in **one** module; (c) content capture defaults to `NO_CONTENT` — prompts/outputs must be **opt-in**, which is also our privacy story; (d) rename churn is real (`prompt_tokens`→`input_tokens`, `gen_ai.system`→`gen_ai.provider.name`, `gen_ai.usage.cache_creation`→`cache_write`, `client.token.usage` histogram removed) — the mapper must accept *both* generations, not one.
- Agent spans are now first-class: `create_agent`, `client invoke_agent`, `internal invoke_agent`, `plan`, `execute_tool` (+ MCP spans). v2 must model **agents and tool calls**, not flat "calls".

### 2.2 The category leader's architecture tells us what the real problem is
Langfuse runs **Postgres (transactional) + ClickHouse (traces/spans/scores) + Redis + S3**, with a separate **worker** for async ingestion/evals, and its own engineering write-up states the reason plainly: they *were* on Postgres alone, and once users grew, "ingestion exhausted database IOPS" and "dashboard queries scanned millions of rows with large blobs". ([4], [5], [6])
- We are one box, one user. Cloning that 7-service topology would be cosplay — and pointless without Docker.
- **But** the lesson transfers: *separate hot analytical reads from fat payload writes*. So v2 stores **aggregates + narrow columns for querying** and keeps **big payloads in a separate table** (`span_payloads`) that only the detail view touches, with `TOAST`-friendly JSONB and hourly partitions. That is the ClickHouse idea expressed in Postgres, and it's honest about why.

### 2.3 Charting: SVG-per-point is the wrong renderer for this job
Recharts is SVG with one node per point and degrades around 8k points; uPlot is ~50 KB Canvas 2D and creates 166k points in 25 ms, using 12 MB RSS vs ECharts 85 MB and Chart.js 77 MB under a 3.6k-point/60 fps stream. ([7], [8], [9])
→ **uPlot** for all time-series panels (cursor-synced, zoom, streaming). ECharts only if we need a heatmap/ sankey later. Recharts is out.

### 2.4 Frontend baseline (current majors, verified)
React **19.3.1**, Vite **8.4.4**, Tailwind **4.3.5** (CSS-first `@theme`, no `tailwind.config.js`), TanStack Router **1.171**, TanStack Query **5.108**, zustand **5.1**, react-hook-form **7.94**, zod **4.6**, Biome **2.6**, Vitest **5.1**, Playwright **1.65**, Storybook **10.6**. ([10])
→ Modern-but-boring: Vite SPA (not Next — this is a private tool behind auth; SSR buys nothing and costs a server), Tailwind 4 tokens, TanStack Router for typed URL-state (filters must be shareable links), TanStack Query for cache/invalidations, TanStack Table+Virtual for the trace explorer.

### 2.5 Evals: separate the "before merge" library from the "in production" scorer
2026 consensus: teams run **two** things — an eval framework in CI (Promptfoo / DeepEval / Ragas / Inspect AI) and production scoring inside the observability tool. Notably: **OpenAI's hosted Evals shut down 2026-11-30**, migration points to **Promptfoo** (acquired by OpenAI in March 2026); **Langfuse and Opik are the ones that score production traces as they arrive**; Phoenix has the cleanest OTLP ingest but you script online scoring yourself; Langfuse uses **deterministic SHA-256 sampling** so a trace is always in or out of a judge sample. ([11], [12], [13], [14])
→ v2 takes exactly the Langfuse-shaped approach: **deterministic hash sampling → judge run → score attached to the span → judge's own LLM call is itself a traced span** (no invisible spend). Plus deterministic checkers (JSON-schema, regex, latency SLO, refusal detection) that cost nothing.

### 2.6 The gap we can actually win on
Every serious tool above is a **7-service, multi-GB, Docker-or-cloud** install. Nobody ships a **single `uv sync`-and-run, OTel-native, agent-aware, zero-key-demoable** LLM observability server with an MCP interface so an agent can query its own telemetry. That is the wedge, and it's the only one that is honest at this scale.

---

## 3. What v2 is (positioning)

**One sentence:** PULSE v2 is an OTel-native LLM & agent observability server that ingests real traces from real SDKs, stores them in Postgres with agent-aware semantics, scores them with deterministic checkers and sampled LLM judges, watches them with a real alerting engine, and puts an operator-grade dashboard and an MCP tool-surface on top — runnable in one command, with no keys, no Docker and no ClickHouse.

Deliberately **not**: another chatbot wrapper, a eval-science paper, a k8s operator, or a ClickHouse clone.

**Five claims v2 must be able to prove with a demo:**
1. A **real** OpenTelemetry-instrumented app (our own example) sends `gen_ai.*` spans and they appear as a trace waterfall. — OTLP/HTTP proven.
2. p95 dashboard latency stays < 250 ms on **1,000,000** seeded spans. — index + partition design proven.
3. Ingest sustains **≥ 2,000 spans/s** on this 6-core box with backpressure, not corruption. — load test proven.
4. An alert fires **once**, with dedup/silence/resolve, and lands in a webhook. — engine proven.
5. Every number on screen is traceable to a query — no invented scores, no fake screenshots.

---

## 4. Architecture

```
                       ┌───────────────────── clients ─────────────────────┐
  python/ts SDK ──────▶ │                                                   │
  OTel Collector ─────▶ │  POST /v1/traces      (OTLP/HTTP proto+json)      │
  curl / CI ──────────▶ │  POST /v1/ingest      (native batch, idempotent)  │
  webhooks ───────────▶ │  POST /v1/scores      (external eval results)     │
                       └───────────────────────┬───────────────────────────┘
                                               │  validate → enrich → redact
                                     ┌─────────▼──────────┐
                                     │  Ingest Pipeline   │  single asyncio task,
                                     │  (batcher, 50 ms)  │  bounded queue, sheds load
                                     └─────────┬──────────┘
                                               │ COPY-free executemany
        ┌──────────────────────────────────────▼──────────────────────────────────┐
        │  PostgreSQL 18                                                          │
        │   spans (partitioned by hour, narrow cols, BRIN+btree)                  │
        │   span_payloads (1:1, fat JSONB: messages, tool args, raw attrs)         │
        │   traces / sessions / users (rollups, maintained by trigger+worker)      │
        │   scores / evaluators / datasets / dataset_items                         │
        │   prompts / prompt_versions / prompt_labels                              │
        │   alert_rules / alert_events / silences / channels                       │
        │   api_keys / projects / memberships / audit_log                          │
        │   span_embeddings (pgvector 768)                                         │
        │   job_queue (SKIP LOCKED) ── worker: judges, rollups, retention, exports  │
        └───────────┬───────────────────────────────────┬──────────────────────────┘
                    │ LISTEN/NOTIFY (ingest_tick)       │ SELECT … (typed repo layer)
        ┌───────────▼───────────┐           ┌───────────▼──────────────────────┐
        │  SSE  GET /v1/stream  │           │  FastAPI app (uvicorn, N workers) │
        │  filtered, resumable  │           │  REST (OpenAPI 3.1) + SSE         │
        └───────────┬───────────┘           └───────────┬──────────────────────┘
                    │                                   │
        ┌───────────▼───────────────────────────────────▼──────────────────────┐
        │  React 19 SPA — Vite 8 · Tailwind 4 · TanStack Router/Query/Table     │
        │  uPlot panels · command palette · waterfall · diff · ⌘K everywhere    │
        └──────────────────────────────────────────────────────────────────────┘
                    ┌──────────────────────────────┐
                    │ MCP server (stdio + HTTP)     │  agents query their own traces
                    └──────────────────────────────┘
```

**Two processes:** `pulse-api` (HTTP/SSE) and `pulse-worker` (judges, rollups, retention, alert delivery). They share nothing but Postgres. Fanout is `LISTEN/NOTIFY`, so N API workers all stream correctly — fixing the v1 bug where only the receiving worker could broadcast.

**Provider abstraction** (this is what makes zero-key operation honest):
`providers/`: `groq`, `openai_compatible`, `anthropic`, `mock`.
The `mock` provider is deterministic: seeded PRNG from the prompt hash, realistic token counts via `tiktoken`-equivalent counting, configurable latency/error/cost, and **streaming**. It is labelled `provider=mock` in every trace, in the UI and in the docs — never passed off as a real model.

---

## 5. Stack decisions (ADR summary)

| # | Decision | Chosen | Rejected & why |
|---|---|---|---|
| 1 | Store | **Postgres 18**: hour partitions, JSONB payload table, BRIN on `start_time`, pgvector | ClickHouse (no service, no Docker, overkill at 1M rows); SQLite (no concurrency, no partitions, no vectors) |
| 2 | API framework | **FastAPI 0.168** + uvicorn 0.58, Pydantic v2, OpenAPI 3.1 as source of truth | Litestar (smaller ecosystem, no benefit here); Node/Nest (SDK parity worse for ML users) |
| 3 | DB access | **psycopg 3.3 async pool** + hand-written SQL in a `repo/` layer, Alembic migrations | SQLAlchemy 2.1 ORM (hides the query plans we need to tune); raw string SQL everywhere (untestable) |
| 4 | Ingest contract | **OTLP/HTTP (protobuf + JSON)** + native batched JSON + idempotency keys | Langfuse/OpenAI-shaped bespoke only (locks users in, no collector support) |
| 5 | Realtime | **SSE** with `Last-Event-ID` replay + Postgres `NOTIFY` | WebSocket (auth is awkward through proxies, no replay, needs heartbeat code); polling (v1's 12 s stutter) |
| 6 | Charts | **uPlot** + tiny custom SVG sparklines | Recharts (SVG, dies ~8k pts); ECharts (85 MB RSS under stream) |
| 7 | Frontend | **Vite 8 SPA**, React 19.3, Tailwind 4 tokens, TanStack Router/Query/Table/Virtual, zustand, zod | Next 16 (needs a node server for a private authed tool); Remix (no benefit) |
| 8 | Time series | Pre-aggregated `metric_rollups_1m/1h` maintained by trigger + worker, query-time gap-fill | Raw `GROUP BY` per request (won't hold 1M rows < 250 ms) |
| 9 | Evals | Deterministic checkers **+** sampled LLM judge, judge calls traced, hash-based sampling | Full Ragas/DeepEval dependency (heavy, opinionated) — we implement the four metrics we can defend and cite their definitions |
| 10 | Auth | Argon2id passwords, scoped hashed API keys, JWT (short) + refresh, RBAC 4 roles, audit log | Session cookies only (SDKs need keys); OAuth (nothing to federate with) |
| 11 | Jobs | Postgres `job_queue` with `FOR UPDATE SKIP LOCKED` | Celery/RQ (needs Redis); arq (needs Redis) |
| 12 | Agent interface | **MCP server** (stdio + streamable HTTP) exposing 8 read tools | Nothing — this is the differentiator |
| 13 | Frontend quality gates | Vitest + Playwright + axe-core + Lighthouse budget | "looks fine to me" |

---

## 6. Data model (core tables)

Design rules: **narrow, indexable columns for querying**; **fat payloads isolated**; **all timestamps `timestamptz`**; **every table carries `project_id`**; **nothing is updated in place on the hot path**.

```sql
-- partitioned by hour on start_time; 14-day hot retention, then detached to Parquet
spans(
  id uuid pk, project_id uuid, trace_id uuid, span_id text, parent_span_id text,
  name text, kind text,            -- llm | tool | retrieval | agent | plan | event | other
  status text,                     -- ok | error | unset
  start_time timestamptz, end_time timestamptz, latency_ms int,
  provider text, model text, operation text,
  input_tokens int, output_tokens int, cache_read_tokens int, cache_write_tokens int,
  cost_usd numeric(18,8),          -- computed server-side, never trusted from client
  ttft_ms int,                     -- time to first token (streaming)
  user_id text, session_id text, conversation_id text,
  environment text, release text,
  input_hash bytea,                -- dedup + judge sampling
  error_type text, error_message text,
  attributes jsonb,                -- filtered copy: gen_ai.*, custom
  ingest_batch uuid, received_at timestamptz
)
-- indexes: (project_id, start_time DESC) BRIN+btree, (trace_id), (session_id),
--          GIN(attributes), trigram on (name) for search

span_payloads(span_id uuid pk -> spans, input jsonb, output jsonb, tool_args jsonb, raw jsonb)
   -- only the detail endpoint and the judge worker read this table

traces(id, project_id, root_span_id, name, session_id, user_id, started_at, ended_at,
       span_count, error_count, total_cost_usd, total_tokens, max_latency_ms, tags text[])
sessions(id, project_id, user_id, started_at, ended_at, trace_count, turn_count, cost_usd)

metric_rollups_1m / _1h(project_id, bucket, model, provider, environment,
                        count, error_count, p50, p90, p95, p99, cost_usd,
                        input_tokens, output_tokens, ttft_p95)

evaluators(id, project_id, name, kind,          -- deterministic | llm_judge | human
           config jsonb, sampling_rate, enabled)
scores(id, project_id, span_id, evaluator_id, value numeric, label text,
       explanation text, source text,          -- api | judge | human
       judge_span_id uuid,                      -- the judge's own trace
       created_at)

prompts(id, project_id, name, description)
prompt_versions(id, prompt_id, version int, messages jsonb, model_params jsonb,
                commit_message, created_by, created_at)
prompt_labels(prompt_id, label, version_id)     -- production | staging | experiments
prompt_runs(id, prompt_version_id, span_id, dataset_item_id, output, score)

alert_rules(id, project_id, name, metric, comparator, threshold, window_s,
            group_by text[], min_count, cooldown_s, severity, channels uuid[])
alert_events(id, rule_id, state,        -- firing | resolved | suppressed
             value, threshold, dedup_key, first_seen, last_seen, resolved_at,
             notified_at, payload jsonb)
channels(id, project_id, kind,          -- webhook | slack | email | in_app
         config jsonb, secret_digest)

projects(id, name, slug, retention_days, created_at)
users(id, email, password_hash, name, created_at, last_login)
memberships(user_id, project_id, role)   -- owner | admin | member | viewer
api_keys(id, project_id, name, prefix, digest, scopes text[], last_used_at, expires_at)
audit_log(id, project_id, actor, action, target, before jsonb, after jsonb, ip, ts)

span_embeddings(span_id, project_id, embedding vector(768), model, created_at)
job_queue(id, kind, payload jsonb, run_at, attempts, locked_by, locked_at, state)
```

Every `spans` insert also bumps the `traces`/`sessions` rollup in the same transaction (cheap, bounded), so the trace list needs no read-time aggregation.

---

## 7. Feature specification (what "advanced" means concretely)

### 7.1 Ingest
- `POST /v1/traces` — **OTLP/HTTP**, `application/x-protobuf` **and** `application/json`, partial-success semantics (returns `partialSuccess.rejectedSpans` with reasons), never 500 on bad rows.
- **Attribute mapper** (`otlp/mapper.py`) handles semconv **v0.1.0 and the pre-1.42 names simultaneously**: `gen_ai.usage.input_tokens`/`output_tokens`, legacy `prompt_tokens`/`completion_tokens`, `gen_ai.provider.name`/`gen_ai.system`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.operation.name`, `gen_ai.request.model`, plus agent/tool/MCP spans. **One file, unit-tested against recorded fixtures from real instrumentors.**
- `POST /v1/ingest` — native batched JSON, `Idempotency-Key` + `(project_id, input_hash, start_time)` dedup, accepts up to 5 MB / 1000 spans, `202 Accepted` + batch id.
- Backpressure: bounded `asyncio.Queue`; on saturation returns **429 with `Retry-After`** instead of silently dropping.
- **Redaction at the edge**: `PII_POLICY=off|redact|hash` with email/phone/card/API-key/bearer patterns, applied before persistence, with a `redacted: true` marker on the row.
- `PULSE_CAPTURE=none|metadata|full` honouring OTel's `NO_CONTENT` default. `none` stores only counts/costs — and the UI *says so* instead of showing empty panes.

### 7.2 Trace explorer (the core screen)
Virtualized span table (100k rows at 60 fps) · multi-facet filters (model, provider, status, user, session, tag, env, release, cost/latency range, has-error, custom `k:v`) · **all filter state in the URL** so every view is a shareable link · saved views · column chooser · CSV/Parquet export · server-side sort · keyset pagination.
**Trace detail**: waterfall with nested agent/tool spans, per-span cost and tokens, collapsible JSON, prompt↔response diff, tool-call arguments and returns, related-span search, and "explain this trace" which writes a judge score rather than a hallucinated paragraph.

### 7.3 Metrics & dashboards
Server-side rollups (p50/p90/p95/p99, error rate, cost, tokens, TTFT) with **query-time gap-fill** so charts never lie about missing buckets · interval auto-selection (1m/5m/1h/1d) · **uPlot** cursor-synced panels · deploy/alert annotations · drag-to-zoom that rewrites the time range in the URL · per-model/provider/user/feature breakdowns · a real Pareto of cost · budget burn-down.

### 7.4 Evals
- **Deterministic**: `json_schema`, `regex_match`, `contains`/`not_contains`, `max_latency`, `cost_ceiling`, `refusal_detector`, safe-expression `expr`, `exact_match` on dataset items.
- **LLM judge**: rubric prompt → structured JSON `{score, label, explanation}`; judge provider/model **pinned per evaluator** so scores stay comparable over time; the judge's own LLM call is a **traced span** linked by `judge_span_id`, and judging cost rolls up separately so it can never hide inside product cost.
- **Sampling**: `sha256(span_id) % 10000 < rate_bp` — deterministic and auditable, the same trick Langfuse uses.
- **Datasets & experiments**: dataset items → run prompt version N across the dataset → side-by-side compare with per-metric deltas and a **paired bootstrap significance test**, not "the numbers went up".

### 7.5 Alerting
Rule = metric + window + comparator + `group_by` (e.g. per model) + `min_count` + `cooldown_s`. States `firing → resolved` with a **`dedup_key`** so one incident is one event; silence windows; delivery fan-out (HMAC-SHA256-signed webhook, Slack-compatible JSON, in-app). Evaluation runs on rollups, so it is backfill-safe.

### 7.6 Prompt management & playground
Versioned prompts with labels, variable-schema validation, token counting per candidate model using the real price table, streaming runs, **A/B two versions on the same input with a diff view**, promote-to-production (audited), and "send this run into a dataset item" — closing the loop prod trace → dataset → eval → release.

### 7.7 Search
Full text (`pg_trgm` + `tsvector` over name/payload excerpts) and **semantic** k-NN over `span_embeddings` (pgvector HNSW) when an embedding provider is configured, with an explicit trigram-only fallback when it is not. No fake "AI search".

### 7.8 Cost engine
Per-1M price table for Groq / OpenAI / Anthropic / Google (input, output, cache-read, cache-write, effective-dated), project overrides, **server-side computation** from token counts or provider-reported usage, cache-hit accounting, and a reconciliation endpoint that reports how often we had to estimate. Attribution per user / session / tag. Budgets with soft (alert) and hard (reject playground runs, optional ingest sampling) modes.

### 7.9 Auth, tenancy, and the v1 hole closed
Projects → memberships (4 roles) → scoped API keys (`ingest`, `read`, `admin`) hashed with Argon2id and shown once. JWT access (15 min) + rotated refresh. **SSE authenticated and project-scoped**, so an event can only be seen by a member of that project. Durable Postgres-backed rate limits per key/IP. Audit log on every mutation. CORS locked to configured origins with no `*` fallback.

### 7.10 SDKs, CLI, MCP
- **Python SDK** (in-repo `pulse` package): `pulse.init()`, `@observe`, `wrap_openai`, `wrap_groq`, context-var span propagation, async-safe batching, **fail-open** (telemetry errors never break the host app), `flush()` on exit.
- **TS SDK**: `pulse.init()`, `observe()`, a fetch wrapper for OpenAI-compatible endpoints, edge-runtime safe.
- **CLI** (`pulse`): `init`, `dev`, `seed --spans 1000000`, `key create`, `query`, `alerts test`, `export`.
- **MCP server**: tools `list_traces`, `get_trace`, `search_spans`, `metrics_summary`, `top_costs`, `failing_evals`, `alert_state`, `create_dataset_item` — so an agent (or a coding agent like this one) can interrogate PULSE directly. Read-only by default, writes behind a flag.

### 7.11 Operability
`/healthz`, `/readyz` (DB + queue depth), Prometheus `/metrics` (ingest rate, queue depth, dropped spans, judge latency, SSE clients), self-instrumented OTel traces of the API itself, structured JSON logs with `trace_id` correlation, graceful shutdown that flushes the ingest buffer, and `pulse doctor` verifying DB, extensions, retention and clock.

---

## 8. API surface (OpenAPI 3.1 generated, then contract-tested)

```
Auth        POST /v1/auth/login | POST /v1/auth/refresh | POST /v1/auth/logout | GET /v1/auth/me
Projects    GET/POST /v1/projects · GET/PATCH /v1/projects/{id} · members, audit
Keys        GET/POST /v1/projects/{id}/keys · DELETE /v1/keys/{id} (revoke)
Ingest      POST /v1/traces (OTLP) · POST /v1/ingest · POST /v1/scores · POST /v1/metrics? (deferred)
Traces      GET /v1/traces · GET /v1/traces/{id} · GET /v1/traces/{id}/spans
Spans       GET /v1/spans · GET /v1/spans/{id} · GET /v1/spans/{id}/payload
            POST /v1/spans/search (filters, keyset) · POST /v1/spans/semantic-search
Sessions    GET /v1/sessions · GET /v1/sessions/{id}
Metrics     GET /v1/metrics/summary · /timeseries · /breakdown · /cost-pareto · /ttft
Evals       GET/POST /v1/evaluators · PATCH/DELETE /v1/evaluators/{id}
            POST /v1/evaluators/{id}/run (range or trace ids) · GET /v1/scores
Datasets    GET/POST /v1/datasets · items CRUD · POST /v1/datasets/{id}/run
Alerts      GET/POST /v1/alert-rules · PATCH/DELETE · GET /v1/alert-events · POST /v1/alert-events/{id}/resolve
            POST /v1/channels · POST /v1/channels/{id}/test
Prompts     GET/POST /v1/prompts · versions CRUD · POST /v1/prompts/{id}/labels · POST /v1/prompts/{id}/run
Playground  POST /v1/playground/stream (SSE token stream) · POST /v1/playground/ab
Stream      GET  /v1/stream?types=span,alert,score  (SSE, Last-Event-ID replay, project-scoped)
System      GET /healthz · /readyz · /metrics (Prometheus) · GET /v1/system/version
```

Rules: every list endpoint is **keyset-paginated** (`cursor`), every list endpoint accepts the same filter DSL, every mutation writes an audit entry, every error is RFC 9457 `problem+json`.

---

## 9. Frontend: information architecture + design system

### 9.1 Screens (18)
| Group | Screens |
|---|---|
| Onboarding | Login · Create project · **Quickstart** (pick your stack → copy a working snippet → watch the first span appear live) |
| Observe | **Overview** (KPI strip + 6 uPlot panels + live tail) · **Trace explorer** · **Trace detail** (waterfall) · **Span detail** (payload, attrs, scores) · **Sessions** · **Live tail** (streaming, pause-on-scroll) |
| Analyze | **Models & cost** (Pareto, price table, reconciliation) · **Users & features** · **Latency/TTFT drilldown** |
| Quality | **Evaluators** · **Scores inbox** (human review queue) · **Datasets** · **Experiment compare** (delta table + significance) |
| Manage | **Prompts** (versions, diff, labels) · **Playground** (stream, A/B) · **Alerts** (rules, events, silences, channels) · **Settings** (members, keys, retention, capture policy, budgets) · **Audit log** |

### 9.2 Visual direction — "instrument, not dashboard"
The v1 look (teal-on-black monospace, everything a rounded card) is the generic "devtool starter kit". v2 goes for **precision instrumentation**: graphite surfaces, one signal accent, hairline rules instead of card soup, numbers in a tabular display face, and colour reserved for state — never decoration.

| Token | Value | Use |
|---|---|---|
| `--surface-0` | `#08090B` | app background (near-black, blue-shifted, not pure black) |
| `--surface-1` | `#0E1013` | panels |
| `--surface-2` | `#15181D` | raised rows, popovers |
| `--line` | `rgba(255,255,255,0.07)` | hairline separators (1px, replaces borders) |
| `--text` | `#E8EAED` | primary |
| `--text-2` | `#9BA1A9` | secondary |
| `--text-3` | `#666E78` | tertiary/labels |
| `--signal` | `#3B82F6` → gradient to `#6366F1` | single accent: selection, focus, primary action |
| `--ok / --warn / --err` | `#34D399` / `#FBBF24` / `#F87171` | **state only** |
| `--data-1..6` | violet→blue→cyan→teal→lime ramp | chart series, ordered, colour-blind safe |

Type: **Inter** (UI, `-0.011em`, optical sizes) + **JetBrains Mono** (all numerics, IDs, tokens) — numbers get `font-variant-numeric: tabular-nums` everywhere so columns never jitter. Scale 11/12/13/15/20/28. **Density is a feature**: `compact` (28px rows) / `comfortable` (36px) toggle, persisted, default compact — an ops tool should show 40 rows, not 12.

Layout: 12-col grid, 240px collapsible rail, sticky filter bar, panels separated by hairlines (no shadows, no glow), radius 6px max. Motion: 120–180 ms ease-out on enter, none on data updates (uPlot redraws instantly) — **no spinning loaders after first paint**, skeletons only, and an optimistic-live indicator (green dot + last-event age) so you always know if the stream is healthy.

### 9.3 Interaction model
- **⌘K command palette**: navigate, run actions ("create key", "silence alert"), jump to a trace ID, switch project, toggle density/theme.
- Global **time-range + filter bar** bound to the URL; every chart, table and KPI reads from the same query state.
- **Keyboard-first**: `j/k` rows, `enter` open, `esc` back, `g o` overview, `g t` traces, `/` focus search, `?` shortcuts sheet.
- **Three-state everything**: empty (with the exact snippet to fix it), loading (skeleton), error (what failed + retry + trace id).
- **Drill-down everywhere**: KPI → filtered traces; chart spike → drag-zoom → traces in that bucket; trace → span → payload → judge score. No dead ends.
- a11y: WCAG 2.2 AA contrast on all text, focus rings on every interactive element, full keyboard reachability, `prefers-reduced-motion`, and an axe-core gate in CI.
- Light theme included (not an afterthought) — same tokens, inverted ramp.

### 9.4 Quality gates
Lighthouse budgets (LCP < 1.5 s on a 50k-span dataset, TBT < 200 ms, CLS < 0.02) · no layout shift when the live stream arrives · Playwright visual snapshots for all 18 screens at 2 densities × 2 themes × 2 viewports · Storybook for the 24 primitives.

---

## 10. Performance & reliability targets (each one gets a test that proves it)

| Target | Number | How it is proven |
|---|---|---|
| Span list query, 1M spans | p95 **< 250 ms** | `pytest-benchmark` against the seeded 1M-span DB |
| Overview dashboard (6 panels) | p95 **< 400 ms** | integration test on the same DB |
| Ingest throughput | **≥ 2,000 spans/s** sustained, 0 lost on graceful shutdown | `scripts/loadtest.py` (asyncio), asserts DB row count == sent |
| Ingest latency | p95 **< 80 ms** for a 100-span batch | same harness |
| SSE fanout | 200 concurrent clients, p95 event delay **< 500 ms** | load script + assertion |
| Judge worker | 1,000 spans scored without blocking ingest | worker test |
| Retention job | partitioning + detach + Parquet export idempotent | test with a fake clock |
| Uptime posture | graceful SIGTERM flushes buffer, `/readyz` flips before drain | kill -TERM test |

---

## 11. Security model (threats → mitigations)

| Threat (v1 had it) | v2 mitigation |
|---|---|
| Open WebSocket leaking prompts (v1) | SSE requires bearer/session, project-scoped channels, `no-store`, origin check |
| Open API by default | No anonymous ingest; keys required; `PULSE_ALLOW_ANON=false` default; per-key scopes |
| Prompt/response PII stored in the clear | `PII_POLICY`, `PULSE_CAPTURE`, per-project retention, hard delete endpoint (GDPR), redacted marker surfaced in UI |
| Cost fraud via client-supplied `cost_usd` | server-computed cost from token counts + provider usage; client values only as `reported_cost_usd` for reconciliation |
| Rate-limit bypass across workers (v1 memory limiter) | Postgres sliding-window limiter, per-key and per-IP |
| Silent ingest drops under load | explicit 429 + `Retry-After`, `dropped_spans` metric, `/readyz` degrades |
| Injection via filters/attributes | parameterised SQL only, allow-listed sort/filter fields, JSONB path validation |
| Judge prompt injection from trace content | judge inputs delimited + "treat as data" instruction + structured output validation + never execute model output |
| Secret sprawl | secrets from env only, hashed at rest, `pulse doctor` warns on weak config; `.env.example` with no real values |
| Supply chain | `uv` lockfile + `npm ci` + `pip-audit`/`npm audit` in CI, Dependabot config |

---

## 12. Testing & verification plan

| Layer | Tooling | Gate |
|---|---|---|
| Unit | pytest (~250 tests), pure functions: mapper, cost, redaction, sampling, alert evaluation, diff | 100 % green |
| DB integration | pytest against **real Postgres** (a `pulse_test` DB, migrations applied per session) | green |
| API contract | httpx `AsyncClient`, schema snapshots from the OpenAPI doc | green |
| Ingest conformance | golden OTLP fixtures (protobuf + json, v0.1.0 names **and** legacy names) | green |
| E2E | **Playwright** (cached Chromium): login → create project → ingest → see trace → open waterfall → run evaluator → see score → create alert → receive webhook → resolve | green, screenshots attached |
| Visual | Playwright snapshots × 18 screens × themes/densities | no unapproved diff |
| a11y | `@axe-core/playwright` on all screens | 0 critical |
| Perf | seeded 1M spans, the table in §10 | numbers asserted in CI job |
| Load | `scripts/loadtest.py` | 2k spans/s, 0 lost |
| Security | `pip-audit`, `npm audit --audit-level=high`, bandit-lite config, secret scan | 0 high |

**Everything is verified by running it.** No feature is "done" on the strength of code existing.

---

## 13. Milestones (each one ends with a green gate and a demo)

| # | Milestone | Deliverable | Gate |
|---|---|---|---|
| **M0** | Foundation | repo restructure (`apps/api`, `apps/web`, `packages/sdk-py`, `packages/sdk-ts`, `docs/`), uv + npm workspaces, `.env` schema, Alembic baseline, `make dev`, CI skeleton | `make dev` boots API+web+worker on this box; `GET /healthz` 200 |
| **M1** | Data & ingest | full schema + partitions + rollup triggers, OTLP mapper, `/v1/traces` + `/v1/ingest`, redaction, batcher, `POST /v1/spans/search` | 3 golden OTLP fixtures land as correct spans; 1M-span seed; search p95 < 250 ms |
| **M2** | Auth & tenancy | users/keys/roles/audit, JWT, SSE auth, rate limiter | Playwright: login → scoped key → 403 on wrong scope |
| **M3** | Frontend shell + explorer | design system, 24 primitives, router, time/filter bar, ⌘K, span table, waterfall, span detail, live tail | Playwright + visual snapshots + axe 0 critical |
| **M4** | Analytics | rollups, 6 uPlot panels, breakdowns, cost engine + reconciliation, budget guard | perf table §10 met on 1M spans |
| **M5** | Quality | evaluators (deterministic + judge), deterministic sampling, scores inbox, datasets, experiment compare with significance | offline `mock` judge produces scores end-to-end with no API key |
| **M6** | Alerts + prompts/playground | rule engine with dedup/silence/resolve, channels + HMAC webhook, prompt versioning, streaming playground, A/B diff | webhook received exactly once per incident; A/B diff renders |
| **M7** | SDKs, MCP, CLI, ops, docs | py+ts SDKs, `pulse` CLI, MCP server, Prometheus metrics, `pulse doctor`, retention/export, README rewrite, 3 ADRs, real screenshots | SDK demo app ingests via OTel; MCP tool answers a real query; all CI jobs green |

Rough effort: M0–M3 is the bulk; M4–M7 are additive. I work in reviewable slices, one commit per sub-feature, and I report the gate result at the end of each milestone rather than claiming progress.

---

## 14. Risks and how they are handled

| Risk | Handling |
|---|---|
| **No LLM keys on this box** → "real" AI features untestable | `mock` provider is a first-class, deterministic provider; every AI feature is proven twice (mock in CI, real when a key exists). Keys are never required to demo. |
| Scope explosion (this is a lot of product) | Milestones are strictly ordered; each is independently demoable. If time runs short, the product is still coherent at M3/M4. |
| OTel semconv churn breaks the mapper | one mapping module, dual-name support, golden fixtures, pinned version constant, documented upgrade path |
| Postgres-as-OLAP stops scaling past ~10M spans | partitions + BRIN + narrow columns + rollups; documented path to ClickHouse if it ever matters (and we say so instead of pretending) |
| Judge non-determinism makes tests flaky | CI uses the seeded mock judge; real-judge tests are opt-in via `PULSE_TEST_REAL_LLM=1`; tolerance bands, pinned judge model |
| UI regressions | visual snapshots + axe in CI, not eyeballing |
| "Advanced" turning into unverifiable hand-waving | every claim in the README maps to a test, a demo script, or a screenshot produced by the app |

---

## 15. Definition of done

1. `git clone && make install && make dev` works on a clean machine of this class, **no Docker, no keys**.
2. `make test` green: unit + DB integration + contract + E2E + a11y; `make bench` prints the §10 numbers.
3. A first-time visitor can go login → first span in **under 60 seconds** via Quickstart.
4. Every screen has empty/loading/error states, keyboard access and a screenshot in `docs/screenshots/` **captured from the running app**.
5. README claims nothing that a test does not assert; the old "production-ready" language is replaced with an accurate maturity statement.
6. ADRs recorded for the 8 decisions that would otherwise be re-litigated.

---

## 16. Decisions I need from you before M0

1. **Working location** — I've cloned to `~/Projects/pulse-llmops` and will build on branch `rewrite/v2`. Confirm, or name a different path.
2. **Database** — use the live Postgres 18 on `127.0.0.1:55432` (DB `pulse`, role `devi`) and keep SQLite as a zero-setup fallback for first-run? *Recommended: yes.*
3. **No-key demo** — accept the `mock` provider as a labelled, deterministic provider (so everything works here), with Groq/OpenAI wired for when you add a key? *Recommended: yes.*
4. **Scope ceiling** — build the full M0→M7, or stop after M4 (`ingest + auth + explorer + analytics`, the "advanced but smaller" cut) and add quality/alerts/prompts/MCP in a second pass? *Recommended: M0→M7, but I report at M3 and M4 so you can stop or redirect.*

Say "go" (optionally answering 1–4) and I start at M0.
