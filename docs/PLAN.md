# PULSE v2 — Engineering Plan

**Codename:** `pulse-llmops` v2
**Status:** in build · tracker: [`TRACKER.md`](./TRACKER.md) · ADRs: [`adr/`](./adr)
**Owner:** Crasta Telvin · **License:** MIT
**Baseline replaced:** `main@711305c` (v1 demo — see §1)

---

## Table of contents

1. [Why a rebuild](#1-why-a-rebuild)
2. [Ground truth](#2-ground-truth)
3. [Research findings](#3-research-findings)
4. [Product definition](#4-product-definition)
5. [Architecture](#5-architecture)
6. [Technology decisions](#6-technology-decisions)
7. [Repository layout](#7-repository-layout)
8. [Data model](#8-data-model)
9. [API contract](#9-api-contract)
10. [Feature specification](#10-feature-specification)
11. [Frontend: IA + design system](#11-frontend-ia--design-system)
12. [Performance & reliability targets](#12-performance--reliability-targets)
13. [Security model](#13-security-model)
14. [Testing & verification](#14-testing--verification)
15. [Milestones & acceptance criteria](#15-milestones--acceptance-criteria)
16. [Operability](#16-operability)
17. [Risks](#17-risks)
18. [Definition of done](#18-definition-of-done)

---

## 1. Why a rebuild

v1 is 903 lines of Python and 268 lines of JS around one flat `calls` table. Measured problems (not opinions):

| # | Problem | Evidence |
|---|---|---|
| 1 | Synchronous LLM call inside `async def` blocks the event loop, including websocket broadcasts | `backend/groq_service.py` + `main.py:/playground` |
| 2 | `/ws` has no authentication; browser middleware cannot cover WebSockets | `main.py` — `@app.websocket("/ws")` has no key check |
| 3 | Broadcast only reaches connections held by the same worker process | module-level `connections: list[WebSocket]` |
| 4 | CI is red | GitHub Actions: both runs `conclusion: failure`; locally `1 failed, 1 passed` — `sqlite3.OperationalError: no such table: calls` |
| 5 | Cost is fictional | `cost_usd` is client-supplied; the bundled example sends `0.0` |
| 6 | "AI analytics" are regex heuristics | `analyzer.py` adds +5 to prompt quality when the prompt contains "list" |
| 7 | Alerts have no lifecycle | one row inserted per call past threshold; no dedup/silence/resolve/delivery |
| 8 | Data model cannot express agents or tools | flat `calls` table, no trace/span/session/parent |
| 9 | Screenshots are hand-authored SVGs | `docs/screenshots/*.svg`, 35 lines of `<text>` |
| 10 | A documented feature does not exist | README "Call Detail Inspector"; `GET /calls/{id}` is never called by the UI |
| 11 | Deploy loses data | `render.yaml` → `DB_PATH=/tmp/pulse.db` |
| 12 | Container build is wrong | `docker-compose.yml` passes `REACT_APP_*` at runtime; CRA bakes them at build time |

v2 keeps the idea (LLM telemetry → operational decisions) and the brand. It replaces the system.

---

## 2. Ground truth

Verified on the target machine before any decision was made:

| Capability | Status | Consequence |
|---|---|---|
| PostgreSQL **18.7** at `127.0.0.1:55432`, role `devi` | live, creatable databases | Postgres is the entire storage tier |
| `vector` **0.8.7**, `pg_trgm` **1.6**, `pgcrypto` | installable | semantic + fuzzy search without sidecars |
| Docker / Podman | absent | native `uv` + `npm`; compose kept as an optional artifact only |
| ClickHouse / Redis / Kafka | absent | no OLAP sidecar, no broker: `LISTEN/NOTIFY` + `SKIP LOCKED` |
| Python **3.14.10**, `uv` **0.14** | present | locked, reproducible Python env |
| Node **26.14**, npm **12.2** | present | Vite 8 / React 19 toolchain |
| Playwright Chromium (1255, 1260) | cached | real E2E and real screenshots |
| `GROQ_API_KEY` / `OPENAI_API_KEY` | **not set** | the product must be fully useful with **zero** LLM keys |
| 6 cores / 23 GB RAM | present | ingest target of 2,000 spans/s is achievable and testable |

**The rule this creates:** every feature must be provable on a clean machine with no Docker, no broker and no API key — and better when a key exists.

---

## 3. Research findings

### 3.1 OpenTelemetry GenAI: the standard, still in `Development`
- GenAI conventions now live in `open-telemetry/semantic-conventions-genai`; core `v1.42.0` (2026‑06‑12) deprecated all `gen_ai.*`.
- First standalone release **v0.1.0 (2026‑11‑21)**, depends on core **v1.45.0**. **All** GenAI spans/metrics/events remain `Development`.
- Attribute churn is real: `gen_ai.usage.prompt_tokens`→`input_tokens`; `gen_ai.system`→`gen_ai.provider.name`; `gen_ai.usage.cache_creation.input_tokens`→`cache_write`; the `gen_ai.client.token.usage` histogram was removed in favour of separate input/output histograms.
- Agent spans are first-class: `create_agent`, `client invoke_agent`, `internal invoke_agent`, `plan`, `execute_tool`, plus MCP spans.
- Default content capture is `NO_CONTENT` — prompts/outputs are opt-in.

**Decisions:** ingest OTLP/HTTP natively · pin semconv `v0.1.0` in one constant · map **both** old and new names · make capture policy an explicit, visible setting · model spans as a tree.

### 3.2 Where the category leader hit the wall
Langfuse states plainly that on Postgres alone "ingestion exhausted database IOPS" and dashboard queries "scanned millions of rows with large blobs"; they now run Postgres + ClickHouse + Redis + S3 with a separate worker.

We cannot run that on one box without Docker, and at 1–10M spans it is not needed. **Transferable lesson:** separate narrow analytical columns from fat payloads, and pre-aggregate.

### 3.3 Charting
Recharts renders one SVG node per point and degrades around 8k points. uPlot is ~50 KB Canvas 2D: 166,650 points in 25 ms; under a 3.6k-point/60 fps stream it uses 10 % CPU / 12.3 MB vs ECharts 70 % / 85 MB and Chart.js 40 % / 77 MB.

**Decision:** uPlot for all time series; server-side aggregation with gap-fill; raw rows never reach the browser.

### 3.4 Evaluation
2026 consensus: one CI-time framework *plus* production scoring. OpenAI's hosted Evals shut down 2026‑11‑30 (migration → Promptfoo). Only Langfuse and Opik score production traces as they arrive; Langfuse uses deterministic SHA‑256 sampling so a trace is always in or out of a sample.

**Decision:** free deterministic checkers + sampled LLM judge whose own call is a traced span; deterministic hash sampling; scores linked by `judge_span_id`.

### 3.5 Stack currency (verified on npm)
React 19.3.1 · Vite 8.4.4 · Tailwind 4.3.5 · TanStack Router 1.171 / Query 5.108 · zustand 5.1 · zod 4.6 · Biome 2.6 · Vitest 5.1 · Playwright 1.65.

---

## 4. Product definition

**One sentence.** PULSE v2 is an OTel-native LLM & agent observability server: it ingests real traces from real SDKs, stores them in Postgres with agent-aware semantics, scores them with deterministic checkers and sampled LLM judges, watches them with a deduplicating alert engine, and puts an operator-grade dashboard plus an MCP tool surface on top — in one `make dev`, with no Docker and no keys.

**Users.** The engineer who owns an LLM feature in production: "why is p95 up, which model costs most, what broke in session 4192, did my prompt change regress quality".

**Non-goals.** Not an eval-research framework, not a vector database, not a Kubernetes operator, not a ClickHouse clone, not a chat UI.

**Wedge.** Every serious competitor installs as 7 services on Docker/K8s or as SaaS. PULSE is one command on Postgres alone, OTLP-first, agent-aware, verifiable against real telemetry, and queryable by an agent through MCP.

**Five claims, each provable on a local machine.**
1. A real OTel-instrumented app produces a trace waterfall.
2. Span list p95 < 250 ms on 1,000,000 spans.
3. Ingest ≥ 2,000 spans/s with zero loss on graceful shutdown.
4. One incident → exactly one alert event → one signed webhook → one resolution.
5. Every number on screen is traceable to a SQL query pinned by a test.

---

## 5. Architecture

```
clients                                           ┌────────── serving ──────────┐
  python/ts SDK ──┐                               │ FastAPI (N uvicorn workers) │
  OTel collector ─┤   POST /v1/traces  (OTLP)     │  REST · OpenAPI 3.1         │
  curl / CI ──────┼─▶ POST /v1/ingest  (native)   │  GET /v1/stream (SSE)       │
  external scorers┤   POST /v1/scores            └───────┬─────────────┬───────┘
  browsers ───────┘                                      │             │
                 validate → map gen_ai.* → redact → batch  │             │
                          │                               │             │
                   ┌──────▼───────┐              LISTEN/NOTIFY          │
                   │ ingest queue │                       │             │
                   │ batcher 50ms │                       │             │
                   └──────┬───────┘                       │             │
                          │                               │             │
     ┌────────────────────▼───────────────────────────────▼─────────────▼──────┐
     │ PostgreSQL 18                                                           │
     │  spans (hour partitions, BRIN)   span_payloads (fat JSONB, isolated)     │
     │  traces · sessions               metric_rollups_1m / _1h                 │
     │  scores · evaluators · datasets  prompts · versions · labels             │
     │  alert_rules · alert_events      projects · users · api_keys · audit     │
     │  span_embeddings (pgvector)      job_queue (SKIP LOCKED)                 │
     └────────────────────┬────────────────────────────────────────────────────┘
                          │
                  ┌───────▼────────┐        ┌──────────────────────┐
                  │ pulse-worker   │        │ MCP server           │
                  │ judges·rollups │        │ stdio + HTTP         │
                  │ alerts·retain  │        │ agents query PULSE   │
                  └────────────────┘        └──────────────────────┘
```

**Processes:** `pulse-api` (HTTP + SSE), `pulse-worker` (judges, rollups, alert evaluation, retention, exports). They share only Postgres. Cross-worker fanout uses `NOTIFY pulse_events, '<json>'`; every API worker holds one `LISTEN` connection and writes to its own SSE clients. This is what makes N workers correct.

**Provider abstraction** (`providers/`): a catalogue of real providers — OpenAI, Anthropic, Google Gemini, Groq,
Mistral, Together, OpenRouter, DeepSeek, xAI, Cerebras, Fireworks, Azure, plus local runtimes (Ollama, LM Studio,
vLLM, llama.cpp). When none is configured, model-dependent endpoints return `503` naming the exact fix. There is
no fallback that fabricates a completion.

---

## 6. Technology decisions

| # | Area | Decision | Rejected, and why |
|---|---|---|---|
| ADR-001 | Store | **PostgreSQL 18**, hour partitions, JSONB payload table, pgvector | ClickHouse (no service, no Docker, overkill ≤10M rows) · SQLite (no concurrency/partitions/vectors) |
| ADR-002 | API | **FastAPI 0.168** + uvicorn, Pydantic v2, OpenAPI 3.1 as contract | Litestar (ecosystem), NestJS (ML-adjacent ergonomics) |
| ADR-003 | DB access | **psycopg 3 async pool** + explicit SQL in `repo/`, plain SQL migrations with a tiny idempotent migrator | SQLAlchemy ORM (hides plans), Alembic (pulls SQLAlchemy in for no gain) |
| ADR-004 | Ingest | **OTLP/HTTP** (protobuf **and** JSON) + native batched JSON + idempotency | proprietary-only SDK protocol (no collector support) |
| ADR-005 | Realtime | **SSE** + `Last-Event-ID` replay + Postgres `NOTIFY` | WebSocket (auth through proxies, no replay); polling (v1's 12 s stutter) |
| ADR-006 | Charts | **uPlot** + hand-rolled SVG sparklines | Recharts (SVG per point), ECharts (memory) |
| ADR-007 | Frontend | **Vite 8 SPA**, React 19, Tailwind 4 tokens, TanStack Router/Query/Table/Virtual, zustand, zod | Next 16 (needs a node server for an authed internal tool) |
| ADR-008 | Jobs | **Postgres queue** with `FOR UPDATE SKIP LOCKED` | Celery/arq/RQ (all need Redis) |
| ADR-009 | Evals | deterministic checkers + sampled LLM judge, judge traced, hash sampling | DeepEval/Ragas dependency (heavy; we implement the metrics we can defend) |
| ADR-010 | Auth | Argon2id + scoped hashed API keys + JWT access/refresh + 4 RBAC roles + audit log | cookie-only (SDKs need keys), OAuth (nothing to federate) |
| ADR-011 | Agent surface | **MCP server** (stdio + streamable HTTP), 8 read tools | none |

---

## 7. Repository layout

```
pulse-llmops/
├── Makefile                     # install · dev · test · bench · seed · lint · e2e
├── README.md                    # rewritten: accurate, screenshot-backed
├── docs/
│   ├── PLAN.md                  # this file
│   ├── TRACKER.md               # living checklist (source of truth for status)
│   ├── ARCHITECTURE.md
│   ├── adr/README.md            # ADR-001..011, one file
│   └── screenshots/             # captured by Playwright from the running app
├── db/
│   ├── migrations/0001_init.sql 0002_*.sql …
│   └── migrate.py               # idempotent, records applied versions
├── apps/
│   ├── api/
│   │   ├── pyproject.toml
│   │   ├── pulse_api/
│   │   │   ├── main.py config.py db.py deps.py errors.py logging.py
│   │   │   ├── security.py                 # argon2, jwt, key hashing, scopes
│   │   │   ├── otlp/{mapper,protobuf,json}.py
│   │   │   ├── ingest/{pipeline,schemas,redact,capture}.py
│   │   │   ├── cost/{prices,engine}.py
│   │   │   ├── providers/{base,openai_compat,anthropic,gemini,ollama,registry}.py
│   │   │   ├── evals/{checkers,sampling,judge,runner}.py
│   │   │   ├── alerts/{evaluate,deliver}.py
│   │   │   ├── stream/{bus,sse}.py
│   │   │   ├── repo/*.py                   # SQL lives here, nowhere else
│   │   │   ├── routes/*.py
│   │   │   └── worker.py
│   │   └── tests/                          # unit + integration (real Postgres)
│   └── web/
│       ├── package.json vite.config.ts tsconfig.json
│       └── src/
│           ├── main.tsx router.tsx
│           ├── styles/tokens.css
│           ├── components/{ui,charts,layout}/
│           ├── features/{auth,onboarding,overview,traces,spans,sessions,metrics,evals,datasets,prompts,playground,alerts,settings}/
│           └── lib/{api,query,sse,fmt,keys}.ts
├── packages/
│   ├── sdk-py/                  # `pulse` — @observe, wrap_openai, batched, fail-open
│   └── sdk-ts/                  # same contract for TS/edge
├── examples/
│   ├── otel_app/                # real OTel instrumentation, real measured spans
│   └── support_bot/             # ported v1 example, now via SDK
├── scripts/{bench.py,loadtest.py,screenshot.mjs}
└── .github/workflows/ci.yml
```

---

## 8. Data model

Rules: **narrow queryable columns**, fat payloads isolated, `timestamptz` everywhere, `project_id` on every row, nothing updated in place on the hot path.

```sql
projects(id uuid pk, name text, slug text unique, retention_days int default 30,
         capture_mode text default 'full',                 -- none | metadata | full
         pii_policy text default 'redact',                  -- off | redact | hash
         budget_usd numeric(12,4), created_at timestamptz)

users(id uuid pk, email citext unique, password_hash text, name text,
      is_active bool, created_at, last_login_at)
memberships(project_id, user_id, role, primary key(project_id,user_id))  -- owner|admin|member|viewer
api_keys(id uuid pk, project_id, name, prefix text, digest text, scopes text[],
         last_used_at, expires_at, revoked_at)
audit_log(id bigserial, project_id, actor_id, actor_label, action, target, meta jsonb, ts)

spans(                                    -- PARTITION BY RANGE (start_time), 1 day per partition
  id uuid, project_id uuid, trace_id uuid, span_id text, parent_span_id text,
  name text, kind text,                   -- llm|tool|retrieval|agent|plan|event|embedding|other
  status text, start_time timestamptz not null, end_time timestamptz, latency_ms int,
  provider text, model text, operation text,
  input_tokens int, output_tokens int, cache_read_tokens int, cache_write_tokens int,
  cost_usd numeric(18,8), ttft_ms int,
  user_id text, session_id text, conversation_id text, environment text, release text,
  input_hash bytea, error_type text, error_message text,
  attributes jsonb, ingest_batch uuid, received_at timestamptz default now(),
  primary key (id, start_time)
)
-- idx: (project_id,start_time desc) btree + BRIN(start_time), (project_id,trace_id),
--      (project_id,session_id), (project_id,model,start_time), GIN(attributes),
--      UNIQUE (project_id, trace_id, span_id, start_time) for idempotency

span_payloads(project_id, span_id, start_time, input jsonb, output jsonb,
              tool_args jsonb, tool_result jsonb, raw jsonb, redacted bool)

traces(project_id, trace_id, root_name, session_id, user_id, started_at, ended_at,
       span_count, error_count, total_cost_usd, total_tokens, max_latency_ms, tags text[])
sessions(project_id, session_id, user_id, started_at, ended_at, trace_count, turn_count, cost_usd)

metric_rollups_1m(project_id, bucket, model, provider, environment,
                  span_count, error_count, p50_ms, p95_ms, p99_ms,
                  input_tokens, output_tokens, cost_usd, ttft_p95_ms, primary key(...))
metric_rollups_1h(...)   -- same shape, maintained by worker

evaluators(id uuid, project_id, name, kind, config jsonb, sampling_bp int,
           enabled bool, created_at)
scores(id bigserial, project_id, span_id, trace_id, evaluator_id, value numeric,
       label text, explanation text, source text,         -- api|judge|human
       judge_span_id uuid, created_at)

datasets(id uuid, project_id, name, description)
dataset_items(id uuid, dataset_id, input jsonb, expected jsonb, meta jsonb)
experiments(id uuid, project_id, dataset_id, prompt_version_id, model, started_at, finished_at)
experiment_items(id bigserial, experiment_id, dataset_item_id, output text,
                 scores jsonb, cost_usd, latency_ms)

prompts(id uuid, project_id, name unique-ish, description)
prompt_versions(id uuid, prompt_id, version int, messages jsonb, model_params jsonb,
                commit_message, created_by, created_at)
prompt_labels(prompt_id, label, version_id)     -- production|staging|candidate
prompt_runs(id uuid, prompt_version_id, span_id, dataset_item_id, output text, created_at)

alert_rules(id uuid, project_id, name, metric, comparator, threshold, window_s,
            group_by text[], min_count int, cooldown_s int, severity, enabled, channel_ids uuid[])
alert_events(id bigserial, rule_id, project_id, dedup_key, state,     -- firing|resolved|suppressed
             value numeric, threshold numeric, first_seen, last_seen, resolved_at,
             notified_at, meta jsonb)
channels(id uuid, project_id, kind, config jsonb, signing_digest text, enabled)
silences(id uuid, project_id, rule_id, starts_at, ends_at, reason)

span_embeddings(project_id, span_id, model text, embedding vector(768), created_at)
job_queue(id bigserial, kind, payload jsonb, run_at, attempts, max_attempts,
          locked_by, locked_at, state, last_error, created_at)
schema_migrations(version text primary key, applied_at timestamptz)
```

Partitioning: a triggerless approach — the migrator pre-creates partitions for ±7 days and `pulse-worker` runs a daily `ensure_partitions` job. Inserts outside the range fall into a `spans_default` partition rather than failing.

---

## 9. API contract

All list endpoints: keyset pagination (`cursor`), shared filter DSL, `RFC 9457 problem+json` errors, audit entry on every mutation.

```
system    GET  /healthz · GET /readyz · GET /metrics · GET /v1/version
auth      POST /v1/auth/register · /login · /refresh · POST /v1/auth/logout · GET /v1/auth/me
projects  GET|POST /v1/projects · GET|PATCH /v1/projects/{id} · GET /v1/projects/{id}/audit
keys      GET|POST /v1/projects/{id}/keys · DELETE /v1/keys/{id}
ingest    POST /v1/traces (OTLP proto|json) · POST /v1/ingest · POST /v1/scores
spans     POST /v1/spans/search · GET /v1/spans/{id} · GET /v1/spans/{id}/payload
traces    GET  /v1/traces · GET /v1/traces/{id} · GET /v1/traces/{id}/spans
sessions  GET  /v1/sessions · GET /v1/sessions/{id}
metrics   GET  /v1/metrics/summary · /timeseries · /breakdown · /cost-pareto · /ttft
evals     GET|POST /v1/evaluators · PATCH|DELETE /v1/evaluators/{id} · POST /v1/evaluators/{id}/run
          GET  /v1/scores · PATCH /v1/scores/{id}  (human review)
datasets  GET|POST /v1/datasets · items CRUD · POST /v1/datasets/{id}/run → experiment
alerts    GET|POST /v1/alert-rules · PATCH|DELETE · GET /v1/alert-events
          POST /v1/alert-events/{id}/resolve · GET|POST /v1/channels · POST /v1/channels/{id}/test
prompts   GET|POST /v1/prompts · /versions · POST /v1/prompts/{id}/labels
          POST /v1/prompts/{id}/run · POST /v1/prompts/{id}/ab
playground POST /v1/playground/stream (SSE) · POST /v1/playground/compare
stream    GET  /v1/stream?types=span,alert,score (SSE, project-scoped, resumable)
```

Filter DSL (shared by every list endpoint):
`?from=&to=&model=&provider=&status=&kind=&user_id=&session_id=&trace_id=&name=&min_cost=&max_cost=&min_latency=&q=&attr=key:value&sort=-start_time&limit=50&cursor=`

---

## 10. Feature specification

### 10.1 Ingest
- `POST /v1/traces` — OTLP/HTTP, `application/x-protobuf` and `application/json`; returns OTLP `ExportTraceServiceResponse` with `partialSuccess.rejectedSpans` and reasons; never 500s on bad data.
- `otlp/mapper.py` maps semconv **v0.1.0 and legacy** names: `gen_ai.usage.input_tokens|output_tokens|prompt_tokens|completion_tokens`, `gen_ai.provider.name|gen_ai.system`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.request.model`, `gen_ai.operation.name`, `gen_ai.agent.*`, `gen_ai.tool.*`, `mcp.*`; span kind inferred from `gen_ai.operation.name` + attribute set.
- `POST /v1/ingest` — native batch (≤1000 spans, ≤5 MB), `Idempotency-Key`, dedup on `(project_id, trace_id, span_id, start_time)` via unique index + `ON CONFLICT DO NOTHING`.
- Backpressure: bounded queue; over capacity → `429` + `Retry-After`; `pulse_ingest_dropped_total` metric.
- Redaction before persistence: email/phone/card/API-key/bearer/JWT patterns; `pii_policy=off|redact|hash`; marks `redacted=true`.
- Capture policy `none|metadata|full`; `none` stores counts and cost only, and the UI states the policy instead of showing blank panes.
- Cost computed server-side from token counts × price table; client-sent cost is stored as `reported_cost_usd` for reconciliation only.

### 10.2 Trace explorer
Virtualized table (TanStack Virtual, 100k rows / 60 fps) · 12 facet filters · all state in the URL (shareable) · saved views · column chooser · CSV/Parquet export · server-side sort · keyset pagination · keyboard `j/k/enter/esc`.
Trace detail: waterfall with nesting, per-span cost/latency/tokens, prompt↔response diff, tool arguments/returns, attribute table, related spans, scores panel, "explain" action that runs a judge and writes a score.

### 10.3 Metrics
Rollups with query-time gap-fill and interval auto-selection (1m→1h→1d) · p50/p90/p95/p99, error rate, cost, tokens, TTFT · cursor-synced uPlot panels · drag-zoom rewrites URL range · cost Pareto · budget burn-down · per-model / provider / user / release breakdowns.

### 10.4 Evaluations
Deterministic checkers: `json_schema`, `regex`, `contains`/`not_contains`, `max_latency`, `cost_ceiling`, `refusal_detector`, `exact_match`, `expression` (safe subset: comparisons over span fields only).
LLM judge: rubric → structured `{score,label,explanation}` validated by schema; provider/model pinned per evaluator; the judge call is itself a span linked via `judge_span_id`; judge cost is reported separately.
Sampling: `hashtextextended(span_id::text, 0) % 10000 < sampling_bp` — deterministic.
Datasets + experiments with per-metric deltas and a pairwise bootstrap significance test.

### 10.5 Alerting
Rule = metric + comparator + threshold + window + `group_by` + `min_count` + `cooldown_s`. Evaluation every 30 s over rollups. `dedup_key = rule_id + group values`. Lifecycle `firing → resolved`; silence windows; delivery to webhook (HMAC-SHA256 `X-Pulse-Signature`), Slack-compatible JSON, and in-app. Test button per channel.

### 10.6 Prompts & playground
Versioned prompts, labels, JS-less variable schema (`{{var}}`), token counting per candidate model, streaming runs over SSE, A/B two versions on one input with a diff view, promote label (audited), "send to dataset item".

### 10.7 Search
Full text via `tsvector` + `pg_trgm` on span name and payload excerpts; semantic k-NN via pgvector HNSW when an embedding provider is configured, with an explicit trigram fallback and a visible note in the UI.

### 10.8 Cost engine
Effective-dated per-1M price table (Groq, OpenAI, Anthropic, Google, Mistral, DeepSeek, xAI, Together), cache-read/write pricing, project overrides, reconciliation report (`estimated` vs `reported`), attribution per user/session/tag, soft + hard budgets.

### 10.9 SDKs, CLI, MCP
- **py**: `pulse.init()`, `@observe`, `trace_llm()`, `wrap_openai`, context-var propagation, background batcher, fail-open, `flush()`.
- **ts**: `init()`, `observe()`, `wrapFetch`, edge-safe, no Node built-ins.
- **CLI**: `pulse init|dev|seed|key|query|doctor|export`.
- **MCP**: `list_traces`, `get_trace`, `search_spans`, `metrics_summary`, `top_costs`, `failing_evals`, `alert_state`, `create_dataset_item`.

---

## 11. Frontend: IA + design system

### 11.1 Screens (18)
Login · Register · Onboarding/Quickstart · Overview · Trace explorer · Trace detail · Span detail · Sessions · Live tail · Models & cost · Users & features · Latency/TTFT · Evaluators · Scores inbox · Datasets · Experiment compare · Prompts · Playground · Alerts · Settings · Audit.

### 11.2 Design direction — "instrument, not dashboard"
Graphite surfaces, hairline rules instead of card soup, **one** signal accent, colour reserved for state.

| Token | Value |
|---|---|
| `--surface-0/1/2` | `#08090B` / `#0E1013` / `#15181D` |
| `--line` | `rgba(255,255,255,.07)` |
| `--text/--text-2/--text-3` | `#E8EAED` / `#9BA1A9` / `#666E78` |
| `--signal` | `#3B82F6` → `#6366F1` |
| `--ok/--warn/--err` | `#34D399` / `#FBBF24` / `#F87171` |
| `--data-1..6` | violet → blue → cyan → teal → lime → pink |
| type | Inter UI, JetBrains Mono numerics, `tabular-nums` |
| density | compact 28 px (default) / comfortable 36 px |
| radius | 6 px max · no shadows · no glow |

### 11.3 Interaction
⌘K palette · `j/k` rows · `g o|t|a` navigation · `/` search · `?` shortcuts · global time+filter bar bound to URL · three states everywhere (empty with the fixing snippet, skeleton, error with trace id) · drill-down from every number · light theme · reduced motion · WCAG 2.2 AA.

---

## 12. Performance & reliability targets

| Claim | Target | Proof |
|---|---|---|
| Span list, 1M spans | p95 < 250 ms | `scripts/bench.py` on seeded DB |
| Overview (6 panels) | p95 < 400 ms | integration test |
| Ingest throughput | ≥ 2,000 spans/s | `scripts/loadtest.py` — measured 2,241 spans/s, 0 lost (see `docs/SCALING.md`) |
| Ingest latency (100-span batch) | p95 < 80 ms | same |
| SSE fanout, 200 clients | p95 delivery < 500 ms | load script |
| Judge worker | 1,000 spans scored without blocking ingest | worker test |
| SIGTERM | zero lost spans | flush test |
| First contentful paint | < 1.5 s | Lighthouse budget in CI |

---

## 13. Security model

| Threat | Mitigation |
|---|---|
| Open realtime channel (v1) | SSE requires bearer/session, project-scoped, origin-checked, `no-store` |
| Anonymous API | keys required for ingest; `PULSE_ALLOW_ANON=false` default |
| PII in prompts | capture policy + redaction + retention + hard delete endpoint |
| Cost fraud | server-computed cost; client value stored only as `reported_` |
| Rate-limit bypass across workers | Postgres sliding window per key/IP |
| Silent drops under load | 429 + `Retry-After` + dropped metric + `/readyz` degradation |
| Filter injection | parameterised SQL only; allow-listed sort/filter keys; JSONB path validation |
| Judge prompt injection | delimited untrusted content + structured output validation + never execute model output |
| Secret sprawl | env-only secrets, hashed at rest, `.env.example` has no values, secret scan in CI |
| Supply chain | `uv.lock`, `package-lock.json`, `pip-audit`, `npm audit --audit-level=high` |

---

## 14. Testing & verification

| Layer | Tool | Gate |
|---|---|---|
| Unit | pytest — mapper, cost, redaction, sampling, checkers, alert evaluation, diff | green |
| Integration | pytest against **real Postgres** (`pulse_test`), migrations per session | green |
| Contract | httpx AsyncClient + OpenAPI snapshot | green |
| Conformance | golden OTLP fixtures (proto + json, new + legacy names) | green |
| E2E | Playwright (cached Chromium): register → project → ingest → waterfall → judge → alert → webhook → resolve | green + screenshots |
| Visual/a11y | Playwright snapshots + `@axe-core/playwright` | 0 critical |
| Perf | seeded 1M spans, §12 table | asserted numbers |
| Load | `scripts/loadtest.py` | measured 2,241 spans/s at 16×50, 0 lost |

**Rule:** no feature is reported done because code exists — only because a test or a real run proves it.

---

## 15. Milestones & acceptance criteria

| # | Milestone | Acceptance criteria (all must pass) |
|---|---|---|
| **M0** | Foundation | `make install` + `make dev` boots API+worker+web on this box; migrations apply from empty DB; `/healthz` 200; CI runs and is green |
| **M1** | Data & ingest | schema + partitions + rollups; OTLP proto & JSON fixtures map correctly (new + legacy names); native ingest idempotent; redaction works; 1M-span seed; span search p95 < 250 ms |
| **M2** | Auth & tenancy | register/login/refresh; scoped keys enforced (ingest/read/admin); authed SSE; durable rate limits; audit rows written |
| **M3** | Shell + explorer | design system + router + filter bar + span table + waterfall + span detail + live tail; axe 0 critical; visual snapshots |
| **M4** | Analytics | 6 uPlot panels on rollups; breakdowns; cost engine + reconciliation; budget guard; §12 perf numbers met |
| **M5** | Quality | deterministic evaluators (no provider needed) + judged scoring with a provider; hash sampling proven; scores inbox; datasets + experiment compare with significance |
| **M6** | Alerts + prompts | dedup/silence/resolve proven; exactly one webhook per incident with valid HMAC; prompt versions + A/B diff + streaming playground |
| **M7** | SDKs · MCP · docs | py + ts SDK demos ingest via OTel; MCP answers a real query; `pulse doctor` green; README rewritten with real screenshots; CI fully green |

---

## 16. Operability

`/healthz` (liveness) · `/readyz` (DB + queue depth + ingest buffer) · Prometheus `/metrics` (`pulse_ingest_spans_total`, `_dropped_total`, `_queue_depth`, `pulse_sse_clients`, `pulse_judge_latency_seconds`, `pulse_alert_evaluations_total`) · self-instrumented OTel traces · structured JSON logs with `trace_id` · graceful SIGTERM that flushes the ingest buffer · `pulse doctor` verifying DB, extensions, partitions, clock skew, retention.

---

## 17. Risks

| Risk | Handling |
|---|---|
| No LLM keys on the box | model-dependent paths are covered by an in-test provider double; production code has no fake provider, and a missing one is reported as a 503 with the fix |
| Scope | strictly ordered milestones, each independently demoable; the product is coherent at M3 and M4 |
| semconv churn | one mapping module, dual-name support, golden fixtures, pinned constant |
| Postgres-as-OLAP ceiling near ~10M spans | partitions + BRIN + rollups; documented ClickHouse migration path, stated honestly |
| Flaky judge tests | a deterministic in-test provider double in CI, tolerance bands, and the judge's model pinned per evaluator |
| UI regressions | visual snapshots + axe in CI |

---

## 18. Definition of done

1. `make install && make dev` works from a clean checkout — no Docker, no keys.
2. `make test` green (unit + integration + contract + E2E + a11y); `make bench` prints the §12 numbers.
3. Login → first span visible in under 60 seconds via Quickstart.
4. Every screen has empty/loading/error states, keyboard access, and a screenshot captured **from the running app**.
5. README claims nothing a test does not assert; maturity is stated accurately.
6. ADRs recorded for the decisions above.
