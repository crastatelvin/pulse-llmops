# PULSE v2 — Build Tracker

Living checklist. **Source of truth for status.** A box is ticked only when its acceptance test passes, not when the code exists.

Legend: `[ ]` not started · `[~]` in progress · `[x]` done & verified

---

## M0 — Foundation

- [x] Monorepo layout (`apps/api`, `apps/web`, `packages/sdk-*`, `db/`, `scripts/`)
- [x] `uv` project + lockfile for the API, Python 3.14
- [ ] Vite 8 + React 19 + TS + Tailwind 4 app builds
- [x] `pulse_api/config.py` — typed settings from env, no secrets in repo
- [x] `db/migrations/0001_init.sql` — full schema, partitions, indexes, pgvector
- [x] `db/migrate.py` — idempotent migrator with `schema_migrations`
- [x] `db/pulse_dev` + `db/pulse_test` created, migrations applied
- [x] `pulse_api/db.py` — psycopg3 async pool, health probe
- [x] `/healthz`, `/readyz`, `/v1/version`
- [x] Structured JSON logging with request/trace ids
- [x] RFC 9457 problem+json error handling
- [x] `make install|dev|test|lint|migrate|seed|bench|e2e`
- [ ] CI workflow (api lint+test, web build+typecheck) — green
- [x] Commit + push

## M1 — Data & ingest

- [ ] `otlp/mapper.py` — semconv v0.1.0 **and** legacy names, kind inference
- [ ] `otlp/protobuf.py` — decode `ExportTraceServiceRequest`
- [ ] `otlp/json.py` — decode OTLP/JSON
- [ ] `POST /v1/traces` — proto + json, `partialSuccess`, never 500 on bad rows
- [ ] `POST /v1/ingest` — native batch, `Idempotency-Key`, `ON CONFLICT DO NOTHING`
- [ ] `ingest/pipeline.py` — bounded queue, 50 ms batcher, graceful flush, 429 backpressure
- [ ] `ingest/redact.py` + capture policy (`none|metadata|full`)
- [ ] `cost/prices.py` + `cost/engine.py` — server-side cost, cache read/write
- [ ] `POST /v1/spans/search` — filter DSL, keyset pagination, 12 facets
- [ ] `GET /v1/spans/{id}` + payload, `GET /v1/traces/{id}`, `/sessions`
- [ ] Rollup maintenance (trigger or worker) + gap-fill query
- [ ] Partition bootstrap + `ensure_partitions` job
- [ ] Golden OTLP fixtures: proto + json, new + legacy names
- [ ] `scripts/seed.py` — 1M spans, realistic distributions
- [ ] Bench: span list p95 < 250 ms on 1M rows
- [ ] Commit + push

## M2 — Auth & tenancy

- [ ] `users` / `projects` / `memberships` / `api_keys` / `audit_log` repos
- [ ] Argon2id password hashing, JWT access (15 min) + refresh rotation
- [ ] `POST /v1/auth/register|login|refresh|logout`, `GET /v1/auth/me`
- [ ] Scoped API keys (`ingest`/`read`/`admin`), prefix lookup + digest verify, shown once
- [ ] RBAC dependency per route; 403 matrix tested
- [ ] Authed, project-scoped SSE
- [ ] Postgres sliding-window rate limiter (per key + per IP)
- [ ] Audit entries on every mutation
- [ ] CORS locked to configured origins
- [ ] Commit + push

## M3 — Shell + explorer

- [ ] Tailwind 4 token layer (`tokens.css`) + theme switch (dark/light)
- [ ] 24 UI primitives (button, input, select, table, badge, dialog, toast, tabs, tooltip, menu, skeleton, empty, error, kbd, sheet, command palette…)
- [ ] TanStack Router with typed routes + URL-bound time/filter state
- [ ] App shell: rail, topbar, global time range, project switcher, ⌘K
- [ ] Span table: virtualized, sortable, resizable, keyboard `j/k`, column chooser
- [ ] Trace waterfall + span detail + payload viewer + diff
- [ ] Live tail over SSE
- [ ] Overview: KPI strip + panels (uPlot)
- [ ] Empty/loading/error states everywhere
- [ ] a11y: axe 0 critical, focus rings, reduced motion
- [ ] Playwright visual snapshots
- [ ] Commit + push

## M4 — Analytics

- [ ] `/v1/metrics/summary|timeseries|breakdown|cost-pareto|ttft`
- [ ] Interval auto-selection + gap-fill
- [ ] Models & cost screen, Users & features screen, Latency/TTFT drilldown
- [ ] Cost reconciliation report
- [ ] Budgets (soft alert / hard block)
- [ ] Perf gates from PLAN §12 asserted in CI
- [ ] Commit + push

## M5 — Quality

- [ ] `evals/checkers.py` — 8 deterministic checkers
- [ ] `evals/sampling.py` — deterministic hash sampling
- [ ] `evals/judge.py` — rubric → structured verdict, judged span linked
- [ ] `POST /v1/evaluators/{id}/run`, scores API, scores inbox
- [ ] Datasets + experiment runs + delta table + bootstrap significance
- [ ] Evaluators / Scores / Datasets / Compare screens
- [ ] Commit + push

## M6 — Alerts + prompts + playground

- [ ] `alerts/evaluate.py` — windowed evaluation on rollups, dedup_key, states
- [ ] Silence windows, auto-resolve, cooldown
- [ ] `alerts/deliver.py` — webhook with HMAC signature, Slack JSON, retries
- [ ] Alerts screen: rules, events, silences, channels + test button
- [ ] Prompts: versions, labels, diff, promote (audited)
- [ ] Playground: SSE streaming, token/cost preview, A/B compare
- [ ] Commit + push

## M7 — SDKs · MCP · ops · docs

- [ ] `packages/sdk-py` — `init`, `@observe`, `wrap_openai`, batched, fail-open
- [ ] `packages/sdk-ts` — same contract, edge-safe
- [ ] `examples/otel_app` — real OTel instrumentation demo
- [ ] `examples/support_bot` — v1 example ported
- [ ] CLI `pulse` — init/dev/seed/key/query/doctor/export
- [ ] MCP server — 8 tools, stdio + HTTP
- [ ] Prometheus `/metrics`, `pulse doctor`, retention + partition detach + Parquet export
- [ ] ADR-001..011 written
- [ ] README rewritten; screenshots captured from the app
- [ ] CI fully green (unit, integration, contract, E2E, a11y, perf)
- [ ] Commit + push

---

## Verification log

| Date | Gate | Result |
|---|---|---|
| M0 | `make dev` boots API + worker + web | API boots, `/readyz` → `migrated: true`; 62 endpoints in OpenAPI |
| M1 | OTLP + native ingest, mapping, 1M-span search | OTLP JSON/protobuf + native batch verified via `scripts/smoke.py`; dedup/idempotency proven by test |
| M2 | Auth, RBAC, SSE auth, rate limits | 58 pytest tests green, including the 401/403 matrix and revoked-key behaviour |
| — | `scripts/smoke.py` (live server) | **33/33 checks** |
| M3 | Design system + shell + explorer + trace detail + live tail | 8 screens build and run; screenshots captured from the app by Playwright |
| M4 | Analytics: rollups-free aggregate queries, 6 panels, cost Pareto | bench on **1,000,000 spans**: span list p95 21.5 ms, summary 242 ms, timeseries 332 ms — all targets met |
