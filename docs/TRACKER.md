# PULSE v2 — Build Tracker

Living checklist. **Source of truth for status.** A box is ticked only when its acceptance test passes, not when the code exists.

Legend: `[ ]` not started · `[~]` in progress · `[x]` done & verified

---

## M0 — Foundation  ✅

- [x] Monorepo layout (`apps/api`, `apps/web`, `db/`, `scripts/`, `docs/adr/`)
- [x] `uv` project for the API, Python 3.14, editable install
- [x] Vite 8 + React 19 + TS + Tailwind 4 app builds (`vite build` → 161 kB gzip)
- [x] `pulse_api/config.py` — typed settings from env, prefix `PULSE_`, no secrets in repo
- [x] `db/migrations/0001..0005` — schema, partitions, rate counters, judge-span type fix, covering index
- [x] `db/migrate.py` — idempotent migrator with `schema_migrations`, `$$`-aware statement splitter
- [x] `db/pulse_dev` + `db/pulse_test` created, migrations applied
- [x] `pulse_api/db.py` — psycopg3 async pool, health probe, statement timeout
- [x] `/healthz`, `/readyz`, `/v1/version`, Prometheus `/metrics`
- [x] Structured JSON logging with request ids; RFC 9457 problem+json errors
- [x] `make install|dev|migrate|seed|test|lint|build|bench|reset`
- [x] CI workflow: ruff + pytest against a `pgvector/pgvector:pg18` service, web typecheck + build
- [x] `ruff check` clean

## M1 — Data & ingest  ✅

- [x] `otlp/mapper.py` — semconv v0.1.0 **and** pre-1.42 **and** OpenInference names; kind inference
- [x] `otlp/protobuf.py` — real `ExportTraceServiceRequest` decode
- [x] `otlp/json.py` — OTLP/JSON decode
- [x] `POST /v1/traces` — proto + json, `partialSuccess`, never 500 on bad rows
- [x] `POST /v1/ingest` — native batch, idempotent via unique index (`ON CONFLICT DO NOTHING`)
- [x] `ingest/pipeline.py` — bounded queue, 50 ms batcher, graceful flush, 429 backpressure
- [x] `ingest/redact.py` + capture policy (`none|metadata|full`) applied before persistence
- [x] `cost/prices.py` + engine — effective-dated per-1M table, cache read/write, server-side
- [x] `POST /v1/spans/search` + `GET /v1/spans` — 12-facet filter DSL, keyset pagination, allow-listed sort
- [x] Traces & sessions rollups rebuilt from spans (idempotent, not incremented)
- [x] Partition bootstrap (`pulse_ensure_partitions`) + worker maintenance
- [x] `scripts/bench_dataset.py` — 1,000,000 synthetic rows in 82 s (12k rows/s via COPY, for index sizing only)
- [x] Bench meets every §12 target (see log below)

## M2 — Auth & tenancy  ✅

- [x] Users / projects / memberships / api_keys / audit repos
- [x] Argon2id hashing, JWT access + refresh, project switch
- [x] `POST /v1/auth/register|login|refresh|switch|logout`, `GET /v1/auth/me`
- [x] Scoped API keys (`read`/`write`/`ingest`/`admin`), digest lookup, shown once, revocable
- [x] RBAC enforced per route; 401/403 matrix tested
- [x] Authed, project-scoped SSE (query credential supported for `EventSource`)
- [x] Durable Postgres rate limiter (per key + per IP, fixed window)
- [x] Audit entry on every mutation; CORS from config with no `*` fallback

## M3 — Shell + explorer  ✅

- [x] Tailwind 4 token layer, dark + light themes, compact/comfortable density
- [x] Primitives: button, input, select, textarea, switch, panel, badge, kpi, tabs, dialog, toast, kbd, skeleton, empty, error, collapse, JSON block, copy
- [x] TanStack Router with URL-bound range/filters; ⌘K palette; `g`+key navigation
- [x] App shell: rail, top bar, live indicator, provider badge, density/theme toggles
- [x] Span table: virtualized (TanStack Virtual), sortable, right-aligned numerics, row peek
- [x] Trace waterfall + span inspector + payload + scores
- [x] Live tail over real SSE with pause/resume
- [x] Empty/loading/error states everywhere
- [x] 8 screenshots captured from the running app (`docs/screenshots`)

## M4 — Analytics  ✅

- [x] `summary` / `timeseries` (gap-filled) / `breakdown` / `cost-pareto` / `ttft` / `prices`
- [x] Interval auto-selection + query-time gap fill
- [x] Overview: 6-KPI strip, switchable trend panels (uPlot), cost Pareto, model table, recent errors, live tail
- [x] Cost-Pareto + price table exposed to the UI
- [x] Perf gates asserted by `scripts/bench.py` on 1M spans

## M5 — Quality  ✅

- [x] 9 deterministic checkers (`json_schema`, `regex`, `contains`, `not_contains`, `max_latency`, `cost_ceiling`, `refusal_detector`, `exact_match`, allow-listed `expression`)
- [x] Deterministic hash sampling (`sha256(evaluator:span) % 10000 < bp`)
- [x] LLM judge: rubric → validated JSON verdict, judge call traced, cost visible, `judge_span_id` link
- [x] `POST /v1/evaluators/{id}/run`, `/v1/scores`, human review PATCH
- [x] Datasets, experiment runs, pairwise bootstrap significance, "not distinguishable from noise" verdict
- [x] Evaluations screen + scores inbox; create/run evaluators from the UI
- [x] Datasets & experiment-compare screens — items, runs, A/B with a paired-bootstrap verdict

## M6 — Alerts + prompts + playground  ✅

- [x] Rule engine on spans windows with `dedup_key`, `cooldown_s`, `min_count`
- [x] `firing → resolved` lifecycle, silence windows, manual resolve
- [x] Delivery: HMAC-SHA256-signed webhook, Slack-compatible payload, retries, per-channel test
- [x] Alerts screen: rules, incidents, evaluate-now, create dialog
- [x] Prompts: versions, variables, labels, label→version resolution with fallback
- [x] `POST /v1/prompts/{id}/run` and `/ab` (two versions, delta of cost/latency/tokens)
- [x] Playground: SSE token streaming, live usage/cost, model compare, price preview
- [x] Prompt screen — versions, variables, labels, run, A/B with deltas
- [x] Alert channels — create, test, delete, attach to a rule

## M7 — Providers · SDK · CLI  `[~]`

- [x] 18 providers: OpenAI, Anthropic (native), Gemini (native), Groq, Mistral,
      Together, OpenRouter, DeepSeek, xAI, Cerebras, Fireworks, Azure
- [x] 5 local runtimes: Ollama (native), LM Studio, vLLM, llama.cpp, custom
- [x] `auto` resolution probes local runtimes, so a running Ollama is found with zero config
- [x] Live model discovery per provider + status/test endpoints + Providers screen
- [x] `packages/sdk-py` — `init`, `@observe`, `span`, `wrap_openai`, batched, fail-open (8 tests)
- [x] CLI `pulse` — `doctor`, `seed`, `query`, `models`, `init`
- [x] `examples/otel_app` — real OTel instrumentation of real HTTP work (measured durations)
- [x] `packages/sdk-ts` — same contract, edge-safe (5 node:test tests)
- [x] Sign-in screen rebuilt as a product surface with a live trace preview
- [x] `examples/otel_app` — real OpenTelemetry SDK + OTLP exporter, verified end to end
- [x] MCP server — 8 read tools over stdio (`packages/mcp-server`), 7/7 smoke checks
- [x] Worker: partitions, alert evaluation, scheduled evals, retention (Parquet export → verify → drop)
- [x] ADR-001..011 recorded (`docs/adr/README.md`)
- [x] README rewritten with screenshots captured from the app
- [x] Browser E2E assertions (`make e2e`) — 16/16 checks, including 'no console errors' and 'no 404s'
- [x] Datasets / experiment-compare, prompt-versions and channel UIs

---

## Known gaps (deliberate)

- `job_queue` exists in the schema and is reported by `/readyz`, but nothing enqueues jobs yet — work runs
  inline in the worker. Reserved for the ClickHouse dual-write in `docs/SCALING.md` §6.
- Multi-region deployment is not implemented; single-region with a replica is.
- ClickHouse is not implemented by design. The triggers and the migration path are written down.

## Verification log

| Date | Gate | Result |
|---|---|---|
| M0 | `make dev` boots API + worker + web | API boots, `/readyz` → `migrated: true`, 62 endpoints |
| M1 | OTLP + native ingest, mapping, dedup | `scripts/smoke.py` 33/33 against a live server |
| M2 | Auth, RBAC, SSE auth, rate limits | 58 pytest tests green (incl. the 401/403 matrix, revoked keys, idempotency, keyset pagination) |
| M3 | Design system, shell, explorer | 8 screens render; screenshots captured by Playwright from the running app |
| M4 | Perf on 1,000,000 spans | span list p95 **21.5 ms**, filtered **246.8 ms**, summary **242.1 ms**, timeseries **331.7 ms**, breakdown **316.4 ms**, facets **266.0 ms** — all targets met |
| M5 | Evals | deterministic checkers without a provider; judged scoring with one; judge call traceable; sampling deterministic |
| M6 | Alerts | fires once, dedups, resolves; webhook signature verified |
| M7 | Providers | 18 providers; `auto` finds local runtimes by probing; model discovery live; 24 provider tests |
| M7 | SDK + CLI | `examples/otel_app` → 12 real spans with parent links and measured durations; `pulse doctor` green |
| — | Tests | **128 passing** (115 API + 8 py SDK + 5 ts SDK) |
| M7 | Retention | cold partition → Parquet (zstd) → row count verified → dropped → audit row; 5 tests, including the abort-when-export-fails path |
| M7 | Semantic search | pgvector k-NN + embeddings via OpenAI-compatible or Ollama endpoints; 9 tests; 503 with remedies when no model is reachable |
| M7 | Embedding backfill | bounded + idempotent, runs from the worker and on demand; 7 tests; verified live against a 768-dim stand-in embedder (4 spans embedded, correct top hit per query) |
| M7 | Scale | minute rollups + read-replica routing; 972 k spans: 7-day summary 261 ms (was 1,168), breakdown 67 ms (was 1,060); 6 tests; approximation flagged in every response |
| M7 | MCP server | 8 tools over stdio; `packages/mcp-server/smoke.py` 7/7 against a live API |
| UI | Sign-in | rebuilt; desktop + 390px screenshots inspected, no console errors |
| M7 | TS SDK | 5 node:test tests (batching, nesting, errors, disabled, failing server) |
| M7 | OTel example | third-party SDK → 12 spans / 3 traces in PULSE, correct kinds and resource attributes |
| M7 | E2E | 21/21 browser checks green against the live stack, including prompts and datasets |
| M7 | Datasets | run endpoint was never exercised by tests and 500'd (missing await); found by the new screen, fixed, two tests added |
| — | Lint | `ruff check` clean for API and SDK |
