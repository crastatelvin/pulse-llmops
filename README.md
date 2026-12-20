# PULSE — LLM & agent observability

**OTel-native tracing, cost accounting, evaluations and alerting for AI applications — on one Postgres database.**

No collector to run, no vendor in the data path, no ClickHouse cluster, and no API key required to try it.

![Overview](docs/screenshots/overview.png)

---

## What this is

PULSE ingests real telemetry from AI applications and turns it into operational answers:

- **Why is p95 latency up?** → per-model, per-release latency trends with gap-filled buckets
- **What is costing money?** → server-side cost from token counts, Pareto by model, cache-read accounting
- **What broke?** → trace waterfall with agent → tool → inference nesting, tool arguments, error types
- **Is quality holding?** → deterministic checkers plus sampled LLM judges, with the judge's own call traced
- **Who finds out?** → deduplicated incidents, silences, HMAC-signed webhooks

It is a single service plus a worker, both talking to Postgres. That is the whole deployment.

---

## Quick start

```bash
git clone https://github.com/crastatelvin/pulse-llmops
cd pulse-llmops
make install                # uv env + node modules
make migrate                # creates and migrates the database
make dev                    # api :8080 · worker · web :5173
```

Open <http://localhost:5173>, create an account, and you get a project and an ingest key.

**No LLM credentials?** PULSE runs a deterministic **mock provider** for the playground and judges, labelled
`mock` everywhere it appears, so every feature is demonstrable offline. Add `PULSE_GROQ_API_KEY` or
`PULSE_OPENAI_API_KEY` to use real models.

Press **Generate demo traces** on the Overview screen to seed realistic multi-span agent traces through the
real ingest path (marked `pulse.demo=true`, never mixed into production data silently).

Requirements: Python ≥ 3.12, Node ≥ 20, PostgreSQL ≥ 15 with the `pgvector`, `pg_trgm` and `pgcrypto`
extensions available. No Docker needed (a compose file is not required and is not shipped).

---

## Send real telemetry

### Any OpenTelemetry-instrumented app (recommended)

Point an OTel exporter at PULSE and use the GenAI semantic conventions — PULSE maps **semconv v0.1.0 and the
pre-1.42 legacy names** at the same time, plus OpenInference attributes:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:8080
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_HEADERS=x-api-key=pulse_<prefix>_<secret>
```

`POST /v1/traces` accepts `application/x-protobuf` **and** `application/json`, returns OTLP
`partialSuccess` semantics, and never fails a whole export because one span was malformed.

### Native batched ingest (any language, one curl)

```bash
curl -X POST http://127.0.0.1:8080/v1/ingest \
  -H "x-api-key: $PULSE_KEY" -H "content-type: application/json" \
  -d '{"sdk":"my-app","spans":[{
        "trace_id":"4bf92f3577b34da6a3ce929d0e0e4736",
        "span_id":"00f067aa0ba902b7",
        "name":"chat.support_reply","kind":"llm",
        "provider":"groq","model":"llama-3.1-8b-instant",
        "input_tokens":412,"output_tokens":128,"duration_ms":820,
        "session_id":"s-1","input":"where is my invoice?","output":"resending it now"
      }]}'
```

Idempotent on `(project, trace, span, start_time)`, so retries and duplicate deliveries are safe.

---

## Providers

Cloud: OpenAI · Anthropic (native Messages API) · Google Gemini (native generateContent) · Groq ·
Mistral · Together · OpenRouter · DeepSeek · xAI · Cerebras · Fireworks · Azure OpenAI.

Local: **Ollama** (native `/api/chat`) · LM Studio · vLLM · llama.cpp · any custom OpenAI-compatible endpoint.

`PULSE_DEFAULT_PROVIDER=auto` resolves in this order: a configured cloud credential → a **reachable
local runtime (probed, not assumed)** → the deterministic mock. Models are discovered from the provider
itself, and the Providers screen shows status, endpoint, credential variable and a one-click test.

```bash
# a local model, no credential, no signup
ollama pull llama3.1
# PULSE finds it automatically and reports it as active
```

## Screens

| | |
|---|---|
| ![Traces](docs/screenshots/traces.png) **Trace explorer** — filters live in the URL, virtualized rows, keyset pagination | ![Trace detail](docs/screenshots/trace-detail.png) **Waterfall** — agent → retrieval → inference → tool, with a span inspector |
| ![Live tail](docs/screenshots/live.png) **Live tail** — real SSE stream, pausable | ![Playground](docs/screenshots/playground.png) **Playground** — token streaming, live cost, every run recorded as a span |
| ![Evaluations](docs/screenshots/evaluations.png) **Evaluations** — deterministic checkers + sampled judges | ![Alerts](docs/screenshots/alerts.png) **Alerts** — one incident per event, dedup/silence/resolve |
| ![Settings](docs/screenshots/settings.png) **Settings** — capture policy, retention, keys, quickstart | |

All screenshots are captured from the running application by `apps/web/scripts/screenshot.mjs`
(real browser → real session → real API). None are mockups.

---

## How it works

```
SDKs / OTel collector ──▶ POST /v1/traces (OTLP) · POST /v1/ingest (native)
                             │ validate → map gen_ai.* → redact → cost → batch
                       ┌─────▼──────────────────────────────┐
                       │ PostgreSQL 18                      │
                       │  spans (hour partitions, BRIN)     │
                       │  span_payloads (fat JSONB, isolated)│
                       │  traces · sessions (rollups)        │
                       │  scores · evaluators · datasets     │
                       │  prompts · alert rules · audit      │
                       │  span_embeddings (pgvector)         │
                       │  job_queue (SKIP LOCKED)            │
                       └─────┬──────────────────────────────┘
                   LISTEN/NOTIFY              │
              ┌──────────▼──────────┐   ┌─────▼────────────┐
              │ GET /v1/stream (SSE)│   │ pulse-worker     │
              │ authed · resumable  │   │ judges·rollups·  │
              └──────────┬──────────┘   │ alerts·retention │
                         │              └──────────────────┘
                   React 19 SPA (Vite, Tailwind 4, uPlot)
```

Design notes worth knowing:

- **Narrow columns for queries, fat payloads isolated** in `span_payloads`, which only the detail view and
  the judge worker read. This is the idea people reach for ClickHouse for, expressed in Postgres.
- **Rollups are recomputed, not incremented**, so retries and out-of-order batches converge.
- **Cost is computed server-side** from an effective-dated price table; a client-supplied cost is stored
  separately as `reported_cost_usd` for reconciliation only.
- **SSE over `LISTEN/NOTIFY`**, so every API worker streams correctly — the v1 design could only reach
  sockets held by the worker that took the request.
- **Judge sampling is deterministic** (`sha256(evaluator, span) % 10000`), so a span is always in or out of a
  sample and any decision can be audited.
- **The judge's own LLM call is a traced span** (`judge_span_id`), so evaluation spend never hides.

---

## API surface

62 endpoints, documented at `/docs` (OpenAPI 3.1). The important ones:

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/traces` | OTLP/HTTP export (protobuf + JSON) |
| `POST` | `/v1/ingest` | Native batched spans, idempotent |
| `POST` | `/v1/scores` | Attach an external evaluation result |
| `GET` | `/v1/spans`, `/v1/traces`, `/v1/sessions` | Query with the shared filter DSL, keyset pagination |
| `GET` | `/v1/metrics/{summary,timeseries,breakdown,cost-pareto,ttft}` | Aggregates with gap-fill |
| `POST` | `/v1/evaluators/{id}/run` | Score a window with deterministic checks or a judge |
| `POST` | `/v1/alerts/evaluate` | Run the rule engine now (also runs in the worker) |
| `POST` | `/v1/prompts/{id}/ab` | A/B two prompt versions on one input |
| `POST` | `/v1/playground/stream` | Streamed completion, recorded as a span |
| `GET` | `/v1/stream` | Authenticated SSE, resumable via `Last-Event-ID` |

Errors are RFC 9457 `application/problem+json`.

---

## MCP — let an agent read its own telemetry

`packages/mcp-server` exposes eight read tools over stdio so a coding agent can ask
"why did p95 spike" instead of reading a dashboard:

| tool | answers |
|---|---|
| `metrics_summary` | KPIs for a window: spans, errors, p50/p95/p99, cost, tokens, TTFT |
| `search_spans` | filtered spans (status, model, min_latency, text) |
| `list_traces` / `get_trace` | recent runs, and one full span tree |
| `top_costs` / `breakdown` | cost Pareto and grouped metrics |
| `failing_evaluations` | scores below 0.5, with explanations |
| `alert_state` | rules and their firing incidents |

```json
{
  "mcpServers": {
    "pulse": {
      "command": "python",
      "args": ["packages/mcp-server/server.py"],
      "env": { "PULSE_ENDPOINT": "http://127.0.0.1:8080", "PULSE_API_KEY": "pulse_..." }
    }
  }
}
```

```bash
PULSE_API_KEY=pulse_... python packages/mcp-server/smoke.py   # 7/7 checks
```

## Verification

```bash
make test        # 58 tests against a real PostgreSQL database
make bench       # performance claims, measured against a running API
python scripts/smoke.py --url http://127.0.0.1:8080   # 33 live checks
```

The suite covers the GenAI mapper (current + legacy + OpenInference names), cost maths, PII redaction,
deterministic sampling, all nine checkers, the auth/RBAC matrix, key revocation, idempotent ingest, capture
policy, keyset pagination, trace/session rollups, metrics, evaluators (including the traced judge), alert
dedup and resolution, prompt rendering and A/B, and SSE authentication.

---

## Measured on 1,000,000 spans

`scripts/seed.py --spans 1000000` then `scripts/bench.py` (Postgres 18.7, 6 cores, no cache in front):

| query | p50 | p95 | target |
|---|---|---|---|
| `GET /v1/spans` (50 rows) | 9.8 ms | 21.5 ms | 250 ms |
| `GET /v1/spans` filtered + sorted by cost | 135.1 ms | 246.8 ms | 250 ms |
| `GET /v1/traces` | 8.9 ms | 12.4 ms | 250 ms |
| `GET /v1/metrics/summary` | 226.9 ms | 242.1 ms | 400 ms |
| `GET /v1/metrics/timeseries` (24 h) | 232.3 ms | 331.7 ms | 400 ms |
| `GET /v1/metrics/breakdown` | 170.8 ms | 316.4 ms | 400 ms |
| `GET /v1/facets` | 108.3 ms | 266.0 ms | 400 ms |

Two changes were made **because** the benchmark failed the first time: a covering index for the summary
window, and reading trace/session totals from their rollup tables instead of `count(DISTINCT …)` over a
million rows (which alone cost ~350 ms).

## Maturity — stated honestly

This is a working system, not a claim of infinite scale.

**Solid:** ingest correctness and idempotency, the GenAI mapping, server-side cost, dedup/resolve alerting,
deterministic sampling, the trace/span model, the test suite.

**Bounded by design:** a single Postgres instance. At a few million spans retention keeps queries fast
(partitions + BRIN + rollups); beyond that, the documented next step is a columnar store, and the repository
does not pretend otherwise.

**Not built yet:** MCP server, Python/TS SDK packages, semantic (pgvector) search UI, and Prometheus wiring
beyond the endpoint. These are tracked in [`docs/TRACKER.md`](docs/TRACKER.md) — the plan is public precisely
so the gap between "planned" and "working" stays visible.

**Security posture:** API keys are shown once and stored as SHA-256 digests; sessions are short-lived HS256
JWTs with membership re-checked per request; SSE is authenticated and project-scoped; capture defaults can be
`none` (counts only) and PII redaction runs before persistence. Rotate `PULSE_JWT_SECRET` for any real
deployment.

---

## Documentation

- [`docs/PLAN.md`](docs/PLAN.md) — the engineering plan: research, architecture, data model, milestones
- [`docs/TRACKER.md`](docs/TRACKER.md) — what is done, with the gate that proved it
- [`docs/adr/`](docs/adr/) — decision records and the alternatives that lost

## License

MIT — see [LICENSE](LICENSE).
