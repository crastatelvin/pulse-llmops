<div align="center">

<img src="docs/screenshots/mark.svg" alt="PULSE" width="72" height="72" />

# PULSE

**LLM &amp; agent observability on one Postgres database.**
OTLP-native ingest · server-side cost · sampled evaluations · deduplicated alerting

[![CI](https://github.com/crastatelvin/pulse-llmops/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/crastatelvin/pulse-llmops/actions/workflows/ci.yml)
[![tests](https://img.shields.io/badge/tests-128%20passing%20%2B%2022%20e2e-34d399?style=for-the-badge)](apps/api/tests)
[![license](https://img.shields.io/badge/license-MIT-3b82f6?style=for-the-badge)](LICENSE)

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white)](apps/api)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?style=for-the-badge&logo=fastapi&logoColor=white)](apps/api)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](db/migrations)
[![React](https://img.shields.io/badge/React-19-61DAFB?style=for-the-badge&logo=react&logoColor=black)](apps/web)
[![Vite](https://img.shields.io/badge/Vite-8-646CFF?style=for-the-badge&logo=vite&logoColor=white)](apps/web)

[![OTLP](https://img.shields.io/badge/ingest-OTLP%2FHTTP-8b5cf6?flat-square)](apps/api/pulse_api/otlp)
[![semconv](https://img.shields.io/badge/gen__ai%20semconv-v0.1.0-22d3ee?flat-square)](docs/PLAN.md)
[![providers](https://img.shields.io/badge/providers-17%20(cloud%20%2B%20local)-a3e635?flat-square)](docs/PLAN.md)
[![MCP](https://img.shields.io/badge/MCP-8%20tools-f472b6?flat-square)](packages/mcp-server)
[![bench](https://img.shields.io/badge/span%20query%20p95-21ms-34d399?flat-square)](#measured-on-1000000-spans)

</div>

<br />

![PULSE overview](docs/screenshots/overview.png)

<br />

## Why this exists

AI features fail in ways ordinary APM cannot see: latency that spikes on one model, cost that
quadruples on one prompt, a tool call that times out inside an agent run. PULSE turns every model
call, tool call and agent step into structured telemetry — then makes it answerable.

It runs as **one FastAPI process, one worker and a Postgres database**. No collector, no ClickHouse,
no Redis, no broker, no vendor in the request path.

| | |
|---|---|
| **Ingest** | OTLP/HTTP (protobuf **and** JSON) plus a native batch API. Partial success, idempotent, backpressure with `Retry-After`. |
| **Model** | Traces → spans (llm, tool, retrieval, agent, plan) → sessions, with parent links and tool arguments. |
| **Cost** | Computed server-side from token counts against an effective-dated price table. Self-hosted runtimes bill at zero. |
| **Quality** | 9 deterministic checkers + sampled LLM judges whose own calls are traced. Deterministic hash sampling. |
| **Alerts** | One incident per breach, deduplicated by rule + group, silenceable, auto-resolving, HMAC-signed webhooks. |
| **Agents** | An MCP server exposes 8 read tools, so an agent can ask about its own telemetry. |
| **Search** | Trigram full-text always; **semantic k-NN over pgvector** when an embedding model is configured — and an explicit "unavailable, here is how to fix it" when not. |
| **Retention** | Cold partitions are exported to Parquet, **read back and verified**, then dropped. |

## Quick start

```bash
make install      # uv environment + node modules
make migrate      # creates and migrates the database
make dev          # api :8080 · worker · web :5173
```

Open **http://localhost:5173**, create an account, and PULSE shows you the ingest key plus a working
snippet. From then on every number on screen comes from telemetry you actually sent.

**Nothing is generated for you.** There is no sample data, no demo workspace and no fake model. If no
model provider is configured, the playground and the judge say so and name the fix — they never return
a plausible-looking answer produced by a stand-in.

<br />

## Screens

<table>
<tr>
<td width="50%"><img src="docs/screenshots/login.png" alt="Sign in" /><br /><sub><b>Sign in</b> — live trace preview, real ingest key on first run</sub></td>
<td width="50%"><img src="docs/screenshots/traces.png" alt="Trace explorer" /><br /><sub><b>Trace explorer</b> — virtualized, filters in the URL, <code>j</code>/<code>k</code> navigation</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/trace-detail.png" alt="Trace detail" /><br /><sub><b>Trace detail</b> — waterfall with a time ruler, span inspector, payload and scores</sub></td>
<td><img src="docs/screenshots/providers.png" alt="Providers" /><br /><sub><b>Providers</b> — 17 providers, local runtimes probed live, model discovery</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/playground.png" alt="Playground" /><br /><sub><b>Playground</b> — provider and model picker, token streaming, live cost</sub></td>
<td><img src="docs/screenshots/evaluations.png" alt="Evaluations" /><br /><sub><b>Evaluations</b> — deterministic checkers and sampled judges</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/prompts.png" alt="Prompts" /><br /><sub><b>Prompts</b> — versions, labels, promote-to-production, A/B with deltas</sub></td>
<td><img src="docs/screenshots/datasets.png" alt="Datasets" /><br /><sub><b>Datasets</b> — regression suites, experiment runs, paired-bootstrap verdicts</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/alerts.png" alt="Alerts" /><br /><sub><b>Alerts</b> — rules, incidents, delivery channels with a test button</sub></td>
<td><img src="docs/screenshots/live.png" alt="Live tail" /><br /><sub><b>Live tail</b> — real SSE stream, pausable, bounded buffer</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/settings.png" alt="Settings" /><br /><sub><b>Settings</b> — capture policy, retention, keys, quickstart</sub></td>
<td><img src="docs/screenshots/mobile-login.png" alt="Mobile" /><br /><sub><b>Responsive</b> — the same product at 390 px</sub></td>
</tr>
</table>

`make screenshot` re-captures every image above from the running app with Playwright. None of them
were captured from a running instance fed by real instrumented spans.

<br />

## Architecture

```
 SDKs / OTel collector / curl
            │
            ▼
 ┌───────────────────────────────┐
 │  ingest                      │   validate → map gen_ai.* → redact → batch
 │  OTLP proto+json · native     │   bounded queue, 429 + Retry-After under load
 └───────────────┬───────────────┘
                 ▼
 ┌───────────────────────────────┐        ┌──────────────────────────┐
 │  PostgreSQL 18               │◀──────▶│  pulse-worker            │
 │  spans (hour partitions)     │        │  judge · alerts ·        │
 │  span_payloads (isolated)    │        │  partitions · retention  │
 │  traces · sessions · scores  │        └──────────────────────────┘
 │  prompts · alerts · keys     │
 └───────────────┬───────────────┘
                 │ LISTEN / NOTIFY
        ┌────────▼─────────┐        ┌──────────────────────────┐
        │  FastAPI · SSE   │───────▶│  React console (Vite 8)  │
        │  67 endpoints    │        │  TanStack · uPlot        │
        └────────┬─────────┘        └──────────────────────────┘
                 │
        ┌────────▼─────────┐
        │  MCP server      │   agents query their own telemetry
        └──────────────────┘
```

Two processes, one database. Cross-worker realtime fan-out uses Postgres `NOTIFY`, which is what
makes SSE correct with more than one API worker.

## Send telemetry

**Any OpenTelemetry-instrumented app** — point your collector at PULSE, or export directly:

```bash
curl -X POST http://127.0.0.1:8080/v1/traces \
  -H 'x-api-key: pulse_...' \
  -H 'content-type: application/json' \
  -d @otlp-export.json
```

The mapper accepts GenAI semconv **v0.1.0**, the **pre-1.42** attribute names and OpenInference's, so
instrumentation written in the last two years lands correctly either way.

**Python SDK** — `pip install ./packages/sdk-py`:

```python
import pulse

pulse.init(endpoint="http://127.0.0.1:8080")     # reads PULSE_API_KEY

@pulse.observe(kind="agent", name="support-workflow")
def handle(ticket):
    with pulse.span("gen_ai.client.inference", kind="llm", model="llama-3.1-8b-instant") as span:
        reply = call_model(ticket)
        span.record_usage(input_tokens=_current.set(self.data), output_tokens=<literal>`., output=reply)
        return reply

client = pulse.wrap_openai(OpenAI())             # every call becomes a span
```

The SDK is **fail-open by design**: telemetry errors are counted, never raised, and a PULSE outage
cannot break the host application. `examples/otel_app` instruments real HTTP work with the official
OpenTelemetry SDK and produces a real 12-span trace.

## Providers

| Cloud | Local |
|---|---|
| OpenAI · Anthropic *(native Messages API)* · Google Gemini *(native `generateContent`)* · Groq · Mistral · Together · OpenRouter · DeepSeek · xAI · Cerebras · Fireworks · Azure OpenAI | **Ollama** *(native `/api/chat`)* · LM Studio · vLLM · llama.cpp · any OpenAI-compatible endpoint |

`PULSE_DEFAULT_PROVIDER=auto` resolves in this order: a configured cloud credential → a **reachable
local runtime (probed, not assumed)**. If neither exists it reports *no provider* and the model-dependent
endpoints return `503` with the setup options. Models are discovered from the provider itself
(`/api/tags`, `/v1/models`, `/models`), and the Providers screen shows status, endpoint, credential
variable and a one-click test.

```bash
ollama pull llama3.1        # PULSE finds it on the next refresh, no configuration
```

## MCP — an agent can read its own telemetry

| tool | answers |
|---|---|
| `metrics_summary` | KPIs for a window: spans, errors, p50/p95/p99, cost, tokens, TTFT |
| `search_spans` | filtered spans (status, model, min_latency, text) |
| `list_traces` / `get_trace` | recent runs, and one full span tree |
| `top_costs` / `breakdown` | cost Pareto and grouped metrics |
| `failing_evaluations` | scores below 0.5, with explanations |
| `alert_state` | rules and their firing incidents |

```json
{ "mcpServers": { "pulse": {
  "command": "python",
  "args": ["packages/mcp-server/server.py"],
  "env": { "PULSE_ENDPOINT": "http://127.0.0.1:8080", "PULSE_API_KEY": "pulse_..." }
} } }
```

## Measured on 1,000,000 spans

`scripts/bench_dataset.py --spans 1000000` (synthetic rows, used only to size indexes) then
`scripts/bench.py` (Postgres 18.7, 6 cores, no cache in front). These benchmark figures are labelled as
synthetic on purpose: they are not application telemetry, and nothing in the product ships sample data.

| query | p50 | p95 | target |
|---|---|---|---|
| `GET /v1/spans` (50 rows) | 9.8 ms | **21.5 ms** | 250 ms |
| `GET /v1/spans` filtered + sorted by cost | 135.1 ms | **246.8 ms** | 250 ms |
| `GET /v1/traces` | 8.9 ms | **12.4 ms** | 250 ms |
| `GET /v1/metrics/summary` | 226.9 ms | **242.1 ms** | 400 ms |
| `GET /v1/metrics/timeseries` (24 h) | 232.3 ms | **331.7 ms** | 400 ms |
| `GET /v1/metrics/breakdown` | 170.8 ms | **316.4 ms** | 400 ms |
| `GET /v1/facets` | 108.3 ms | **266.0 ms** | 400 ms |

Two changes were made **because** the benchmark failed the first time: a covering index for the
summary window, and reading trace/session totals from rollup tables instead of `count(DISTINCT …)`
over a million rows (which alone cost ~350 ms).

## API

`GET /v1/spans` · `/traces` · `/sessions` · `/metrics/{summary,timeseries,breakdown,cost-pareto,ttft}`
`POST /v1/traces` (OTLP) · `/v1/ingest` · `/v1/scores` · `/v1/playground/{stream,compare}`
`/v1/evaluators` · `/v1/datasets` · `/v1/experiments` · `/v1/prompts` · `/v1/alert-rules` · `/v1/alerts/evaluate`
`/v1/providers` (17, with discovery) · `GET /v1/stream` (SSE) · `/healthz` · `/readyz` · `/metrics`

OpenAPI 3.1 at **/docs**. Errors are RFC 9457 `problem+json`. Lists are keyset-paginated and share one
filter DSL: `from, to, model, provider, status, kind, session_id, user_id, q, min_cost, max_cost, min_latency, max_latency, attr=k:v, sort, limit, cursor`.

## Semantic search — with an honest failure mode

`POST /v1/spans/semantic-search` embeds the query and does k-NN over `span_embeddings` (pgvector, HNSW).
`POST /v1/spans/{id}/embed` indexes one span's captured content.

It needs an embedding model, and says so plainly. With none configured, or with one that is not
answering, the API returns **503 with the exact options** rather than quietly running a keyword search
under a semantic name:

```bash
ollama pull nomic-embed-text        # 768 dims, no credential
# or: PULSE_OPENAI_API_KEY=... (text-embedding-3-small at 768 dims)
curl localhost:8080/v1/embeddings/status
```

The Explorer exposes the same thing: a **Semantic** toggle that searches when it can, shows how many
spans are indexed and how many are missing, and states the reason (with remedies) when it cannot.

**Backfill** indexes a project's history: `POST /v1/embeddings/backfill` (or the *Index missing*
button) embeds spans that are not searchable yet — bounded, idempotent, and it skips spans whose
capture policy left them with no content. `pulse-worker` calls the same function on its cycle, so the
index keeps up as data arrives.

`scripts/fake_ollama.py` is a 768-dim bag-of-words stand-in for Ollama's embedding endpoint: enough to
verify capture → backfill → pgvector → kNN → UI without a download. It is labelled as a stand-in,
because retrieval *quality* needs a real model.

## Scale — rollups, not a second database

Dashboards read pre-aggregated minutes for ranges longer than a day, and the response says which path
answered it. On 972 k spans, a 7-day window:

| query | raw spans | rollups | |
|---|---|---|---|
| `summary` | 1,168 ms | **261 ms** | 4.5x |
| `timeseries` (hourly) | 1,602 ms | **259 ms** | 6.2x |
| `breakdown` by model | 1,060 ms | **67 ms** | 15.8x |

Over HTTP a 7-day summary is **268 ms p50** — the same latency as the raw 24-hour query with 8.4x the
data. Percentiles come from weighted minute percentiles, so responses carry
`approximate_percentiles: true` and the exact path stays available under the threshold.

`PULSE_DATABASE_READ_URL` routes those reads to a replica when one exists; without it the read pool is
the primary. [`docs/SCALING.md`](docs/SCALING.md) states the exact conditions where this stops being
enough and the step-by-step ClickHouse migration — and why doing it now would be premature.

## Retention — export, verify, then drop

Daily partitions older than a project's `retention_days` are written to Parquet, **read back and
counted**, and only then dropped. If any step fails the partition stays. The rule: nothing is deleted
before it is readable somewhere else.

```bash
GET  /v1/retention        # partitions, ages, which ones are cold
POST /v1/retention/run    # export → verify → drop (admin scope)
```

Verified end to end: a cold partition of 3 spans → `spans_20260110.parquet` (zstd, 8.3 kB) → 3 rows
read back → partition dropped → audit entry written. `pulse-worker` runs the same function on its
6-hour cycle, and the catch-all `spans_default` partition is exported but never dropped (out-of-range
rows land there, so removing it would break inserts).

## Privacy and security

- **Capture policy is a setting**: `none` (counts and cost only) · `metadata` · `full`.
- **PII redaction runs before persistence** — email, phone, card, SSN, AWS keys, JWTs, bearer tokens, private keys — in `off` / `redact` / `hash` mode, and the row is marked.
- Argon2id passwords, scoped API keys (`read`/`write`/`ingest`/`admin`) stored as digests and shown once, short-lived JWTs with membership re-checked per request, RBAC, audit log, durable Postgres rate limits.
- Realtime is **authenticated SSE**, project-scoped — not an open WebSocket.
- Judge prompts treat trace content as untrusted data and validate a JSON verdict before storing it.

## Layout

```
apps/api        FastAPI service (ingest, repo layer, evals, alerts, providers, worker)
apps/web        React console (Vite 8 · Tailwind 4 · TanStack · uPlot)
packages/       sdk-py (with CLI) · mcp-server
db/migrations   numbered SQL, applied by db/migrate.py
scripts/        bench_dataset.py · bench.py · smoke.py · loadtest.py
docs/           PLAN.md · TRACKER.md · adr/ · screenshots/
```

## Verification

```bash
make test        # 82 API tests against a real PostgreSQL database
make smoke       # 33 end-to-end checks against a running server
make bench       # the performance table above
make e2e         # Playwright (driver + screenshots)
```

128 tests (115 API + 8 Python SDK + 5 TypeScript SDK) plus **22 browser assertions** in `make e2e`, which
also fails on any console error or 404. CI runs ruff, migrations and the API suite against a
`pgvector/pg18` service, plus a web typecheck and build.

## Maturity — stated honestly

Production-grade: ingest correctness and idempotency, the cost engine, the data model and its
indexes, auth and scoping, the benchmarked query paths, the SDK's fail-open behaviour.

Not finished: multi-region deployment. ClickHouse remains unimplemented by design — the triggers and the
migration path are written down in [`docs/SCALING.md`](docs/SCALING.md) rather than pretended away.

## Documentation

[`docs/PLAN.md`](docs/PLAN.md) — architecture and decisions · [`docs/TRACKER.md`](docs/TRACKER.md) — verified state
[`docs/SCALING.md`](docs/SCALING.md) — what was measured, and when to move to ClickHouse
[`docs/adr/`](docs/adr/README.md) — 11 decision records with the alternatives that were rejected

## License

MIT — see [LICENSE](LICENSE).

<div align="center"><sub>Built to be checked, not believed: every claim above has a test, a benchmark or a screenshot behind it.</sub></div>
