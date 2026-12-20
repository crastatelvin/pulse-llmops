/**
 * Typed API client.
 *
 * - one place that knows about auth and error shapes
 * - RFC 9457 problem+json errors are surfaced as `ApiError` with the title and
 *   detail the backend actually sent, never a generic "something failed"
 */

export type Scope = "read" | "write" | "ingest" | "admin";

export interface Tokens {
  access_token: string;
  refresh_token: string;
  expires_in: number;
  token_type: string;
}

export interface Project {
  id: string;
  name: string;
  slug: string;
  role?: string;
  retention_days?: number;
  capture_mode?: string;
  pii_policy?: string;
  budget_usd?: number | null;
  spans_24h?: number;
}

export interface Span {
  span_id: string;
  trace_id: string;
  parent_span_id: string | null;
  name: string;
  kind: string;
  status: string;
  start_time: string;
  end_time: string | null;
  latency_ms: number | null;
  provider: string | null;
  model: string | null;
  operation: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number;
  ttft_ms: number | null;
  user_id: string | null;
  session_id: string | null;
  environment: string | null;
  release: string | null;
  error_type: string | null;
  error_message: string | null;
  attributes: Record<string, unknown>;
}

export interface Trace {
  trace_id: string;
  root_name: string;
  session_id: string | null;
  user_id: string | null;
  started_at: string;
  ended_at: string | null;
  span_count: number;
  error_count: number;
  total_cost_usd: number;
  total_tokens: number;
  max_latency_ms: number;
  environment: string | null;
}

export interface Summary {
  span_count: number;
  trace_count: number;
  session_count: number;
  error_count: number;
  error_rate_pct: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  avg_latency_ms: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  ttft_p95_ms: number | null;
  errors?: Span[];
  window?: { from: string; to: string };
}

export interface SeriesPoint {
  bucket: string;
  span_count: number;
  error_count: number;
  error_rate_pct: number;
  cost_usd: number;
  tokens: number;
  avg_latency_ms: number;
  p95_ms: number;
  ttft_p95_ms: number | null;
}

export interface BreakdownRow {
  key: string;
  span_count: number;
  error_count: number;
  cost_usd: number;
  tokens: number;
  avg_latency_ms: number;
  p95_ms: number;
  share_pct?: number;
  cumulative_pct?: number;
}

export interface Evaluator {
  id: string;
  name: string;
  kind: "deterministic" | "llm_judge" | "human";
  config: Record<string, unknown>;
  sampling_bp: number;
  enabled: boolean;
  score_count?: number;
  avg_value?: number | null;
}

export interface Score {
  id: number;
  span_id: string;
  trace_id: string | null;
  value: number;
  label: string;
  explanation: string;
  source: string;
  created_at: string;
  evaluator: string;
  kind?: string;
  judge_span_id?: string | null;
}

export interface AlertRule {
  id: string;
  name: string;
  metric: string;
  comparator: string;
  threshold: number;
  window_s: number;
  group_by: string[];
  min_count: number;
  cooldown_s: number;
  severity: string;
  enabled: boolean;
  channel_ids: string[];
  firing?: number;
}

export interface AlertEvent {
  id: number;
  rule_id: string;
  rule: string;
  state: "firing" | "resolved" | "suppressed";
  value: number;
  threshold: number;
  dedup_key: string;
  first_seen: string;
  last_seen: string;
  resolved_at: string | null;
  notified_at: string | null;
  meta: Record<string, unknown>;
}

export interface Filters {
  from?: string;
  to?: string;
  model?: string;
  provider?: string;
  status?: string;
  kind?: string;
  q?: string;
  sort?: string;
  limit?: number;
  cursor?: string;
  [key: string]: string | number | undefined;
}


export interface ProviderInfo {
  id: string;
  label: string;
  kind: "cloud" | "local";
  protocol: string;
  base_url: string;
  credential_env: string;
  configured: boolean;
  reachable?: boolean;
  detail?: string;
  capabilities: string[];
  default_models: string[];
  notes: string;
}

export interface ProviderCatalog {
  active: string;
  mocked: boolean;
  reason: string;
  items: ProviderInfo[];
}

export interface ProviderTestResult {
  ok: boolean;
  provider: string;
  model: string;
  mocked?: boolean;
  output?: string;
  latency_ms?: number;
  input_tokens?: number;
  output_tokens?: number;
  error?: string;
  took_ms?: number;
}


export interface PromptSummary {
  id: string;
  name: string;
  description: string;
  created_at: string;
  version_count: number;
  production_version: number | null;
}

export interface PromptMessage {
  role: string;
  content: string;
}

export interface PromptVersion {
  id: string;
  version: number;
  messages: PromptMessage[];
  model_params: Record<string, unknown>;
  commit_message: string;
  created_at: string;
  variables?: string[];
}

export interface PromptDetail {
  prompt: { id: string; name: string; description: string; created_at: string };
  versions: PromptVersion[];
  labels: { label: string; version_id: string }[];
}

export interface PromptRunResult {
  version: number;
  version_id: string;
  model: string;
  provider: string;
  mocked: boolean;
  output: string;
  latency_ms: number;
  cost_usd: number;
  price_known: boolean;
  rendered_messages: PromptMessage[];
  estimated_prompt_tokens: number;
  input_tokens?: number;
  output_tokens?: number;
}

export interface Dataset {
  id: string;
  name: string;
  description: string;
  created_at: string;
  item_count: number;
  experiment_count: number;
}

export interface DatasetItem {
  id: string;
  input: Record<string, unknown>;
  expected: unknown;
  meta: Record<string, unknown>;
  created_at: string;
}

export interface Experiment {
  id: string;
  dataset_id: string;
  dataset: string;
  model: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  summary: Record<string, unknown>;
}

export interface Channel {
  id: string;
  kind: string;
  name: string;
  enabled: boolean;
  config: Record<string, unknown>;
}

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, title: string, detail: string) {
    super(detail || title);
    this.status = status;
    this.title = title;
    this.detail = detail;
  }
  title: string;
}

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";

let accessToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

export function setAccessToken(token: string | null) {
  accessToken = token;
}

export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("accept", "application/json");
  if (init.body && !headers.has("content-type")) headers.set("content-type", "application/json");
  if (accessToken) headers.set("authorization", `Bearer ${accessToken}`);

  const response = await fetch(`${BASE}${path}`, { ...init, headers });
  if (response.status === 401) {
    onUnauthorized?.();
  }
  if (!response.ok) {
    let title = response.statusText;
    let detail = "";
    try {
      const body = await response.json();
      title = body.title ?? title;
      detail = body.detail ?? "";
      if (Array.isArray(body.errors) && body.errors.length) {
        detail = body.errors.map((e: { field: string; message: string }) => `${e.field}: ${e.message}`).join("; ");
      }
    } catch {
      detail = await response.text().catch(() => "");
    }
    throw new ApiError(response.status, title, detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function qs(params: Record<string, unknown> = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const out = search.toString();
  return out ? `?${out}` : "";
}

// --- auth ------------------------------------------------------------------
export const auth = {
  register: (body: { email: string; password: string; name: string; project_name: string }) =>
    request<{ user: { id: string; email: string }; project: Project; api_key: { plaintext: string }; tokens: Tokens }>(
      "/v1/auth/register",
      { method: "POST", body: JSON.stringify(body) },
    ),
  login: (body: { email: string; password: string }) =>
    request<{ user: { id: string; email: string; name: string }; project: Project; projects: Project[]; tokens: Tokens }>(
      "/v1/auth/login",
      { method: "POST", body: JSON.stringify(body) },
    ),
  me: () => request<{ project_id: string; scopes: string[]; role: string; user?: { email: string }; projects?: Project[] }>("/v1/auth/me"),
  /** Seed the freshly created demo workspace so the dashboard is never empty. */
  seedDemo: () =>
    request<{ traces: number; spans: number }>("/v1/demo/generate", {
      method: "POST",
      body: JSON.stringify({ traces: 6 }),
    }),
  switchProject: (project_id: string) =>
    request<{ tokens: Tokens }>("/v1/auth/switch", { method: "POST", body: JSON.stringify({ project_id }) }),
};

// --- observability ---------------------------------------------------------
export const api = {
  version: () => request<{ version: string; semconv_genai: string; provider: { active: string; mocked: boolean; reason: string } }>("/v1/version"),

  projects: () => request<{ items: Project[] }>("/v1/projects"),
  project: (id: string) => request<Project & { stats: Record<string, number> }>(`/v1/projects/${id}`),
  updateProject: (id: string, body: Record<string, unknown>) =>
    request<Project>(`/v1/projects/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  keys: (id: string) =>
    request<{ items: { id: string; name: string; prefix: string; scopes: string[]; created_at: string; last_used_at: string | null; revoked_at: string | null }[] }>(
      `/v1/projects/${id}/keys`,
    ),
  createKey: (id: string, body: { name: string; scopes: string[] }) =>
    request<{ key: { id: string; prefix: string; scopes: string[] }; plaintext: string }>(`/v1/projects/${id}/keys`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  revokeKey: (id: string) => request<void>(`/v1/keys/${id}`, { method: "DELETE" }),
  audit: (id: string) => request<{ items: { id: number; actor_label: string; action: string; target: string; ts: string }[] }>(`/v1/projects/${id}/audit`),

  spans: (filters: Filters) => request<{ items: Span[]; next_cursor: string | null }>(`/v1/spans${qs(filters)}`),
  span: (id: string) => request<Span>(`/v1/spans/${id}`),
  spanPayload: (id: string) =>
    request<{ input: unknown; output: unknown; tool_args: unknown; tool_result: unknown; redacted: boolean }>(`/v1/spans/${id}/payload`),
  spanScores: (id: string) => request<{ items: Score[] }>(`/v1/spans/${id}/scores`),
  semanticSearch: (body: { query: string; limit?: number }) =>
    request<{
      query: string;
      count: number;
      model: { provider: string; dim: number };
      items: {
        span_id: string;
        trace_id: string;
        name: string;
        kind: string;
        status: string;
        model: string | null;
        latency_ms: number | null;
        cost_usd: number;
        start_time: string;
        similarity: number;
      }[];
    }>("/v1/spans/semantic-search", { method: "POST", body: JSON.stringify(body) }),
  backfillSpans: (limit = 100) =>
    request<{ candidates: number; embedded: number; skipped_empty: number; remaining: number; provider: string; error: string }>(
      "/v1/embeddings/backfill",
      { method: "POST", body: JSON.stringify({ limit }) },
    ),
  embeddingsStatus: () =>
    request<{
      available: boolean;
      reason?: string;
      provider?: string;
      model?: string;
      dim?: number;
      observed_dim?: number;
      indexed_spans: number;
      missing_spans: number;
      options: string[];
    }>(
      "/v1/embeddings/status",
    ),
  facets: (hours = 24) => request<Record<string, { value: string; count: number }[]>>(`/v1/facets?hours=${hours}`),

  traces: (filters: Filters) => request<{ items: Trace[]; next_cursor: string | null }>(`/v1/traces${qs(filters)}`),
  trace: (id: string) => request<{ trace: Trace; spans: Span[] }>(`/v1/traces/${id}`),
  sessions: (filters: Filters) => request<{ items: { session_id: string; user_id: string | null; started_at: string; trace_count: number; span_count: number; cost_usd: number }[] }>(`/v1/sessions${qs(filters)}`),

  summary: (params: Filters) => request<Summary>(`/v1/metrics/summary${qs(params)}`),
  timeseries: (params: Filters) => request<{ interval: string; step_seconds: number; points: SeriesPoint[] }>(`/v1/metrics/timeseries${qs(params)}`),
  breakdown: (params: Filters & { by: string }) => request<{ by: string; items: BreakdownRow[] }>(`/v1/metrics/breakdown${qs(params)}`),
  costPareto: (params: Filters) => request<{ total_cost_usd: number; items: BreakdownRow[] }>(`/v1/metrics/cost-pareto${qs(params)}`),
  prices: () => request<{ per_million_tokens: { pattern: string; provider: string; input_per_m: number; output_per_m: number }[] }>("/v1/metrics/prices"),

  evaluators: () => request<{ items: Evaluator[]; checkers: string[] }>("/v1/evaluators"),
  createEvaluator: (body: Record<string, unknown>) => request<Evaluator>("/v1/evaluators", { method: "POST", body: JSON.stringify(body) }),
  runEvaluator: (id: string, params: Filters = {}) =>
    request<{ evaluator: string; judged: number; skipped_by_sampling: number; failed: number; provider: string }>(
      `/v1/evaluators/${id}/run${qs(params)}`,
      { method: "POST" },
    ),
  scores: (params: Filters = {}) => request<{ items: Score[] }>(`/v1/scores${qs(params)}`),
  reviewScore: (id: number, body: Record<string, unknown>) => request<Score>(`/v1/scores/${id}`, { method: "PATCH", body: JSON.stringify(body) }),

  alertRules: () => request<{ items: AlertRule[]; metrics: string[] }>("/v1/alert-rules"),
  createRule: (body: Record<string, unknown>) => request<AlertRule>("/v1/alert-rules", { method: "POST", body: JSON.stringify(body) }),
  deleteRule: (id: string) => request<void>(`/v1/alert-rules/${id}`, { method: "DELETE" }),
  alertEvents: (params: Filters = {}) => request<{ items: AlertEvent[] }>(`/v1/alert-events${qs(params)}`),
  resolveEvent: (id: number) => request<AlertEvent>(`/v1/alert-events/${id}/resolve`, { method: "POST" }),
  evaluateAlerts: () => request<{ transitions: unknown[] }>("/v1/alerts/evaluate", { method: "POST" }),
  channels: () => request<{ items: { id: string; kind: string; name: string; enabled: boolean; config: Record<string, unknown> }[] }>("/v1/channels"),


  providers: () => request<ProviderCatalog>("/v1/providers"),
  refreshProviders: () =>
    request<{ ok: boolean; active: string; mocked: boolean; reason: string }>("/v1/providers/refresh", {
      method: "POST",
    }),
  providerModels: (id: string) =>
    request<{
      provider: string;
      label: string;
      kind: string;
      configured: boolean;
      models: string[];
      count: number;
      took_ms: number;
    }>(`/v1/providers/${id}/models`),
  providerStatus: (id: string) =>
    request<ProviderInfo & { reachable: boolean; detail: string }>(`/v1/providers/${id}/status`),
  testProvider: (id: string, model: string) =>
    request<ProviderTestResult>(`/v1/providers/${id}/test`, {
      method: "POST",
      body: JSON.stringify({ model }),
    }),


  // --- prompts ---
  prompts: () => request<{ items: PromptSummary[] }>("/v1/prompts"),
  prompt: (id: string) => request<PromptDetail>(`/v1/prompts/${id}`),
  promptVersions: () =>
    request<{ items: { id: string; version: number; prompt_id: string; prompt_name: string; label: string | null; commit_message: string }[] }>(
      "/v1/prompt-versions",
    ),
  createPrompt: (body: { name: string; description?: string }) =>
    request<PromptSummary>("/v1/prompts", { method: "POST", body: JSON.stringify(body) }),
  addVersion: (id: string, body: { messages: PromptMessage[]; commit_message?: string; model_params?: Record<string, unknown> }) =>
    request<PromptVersion>(`/v1/prompts/${id}/versions`, { method: "POST", body: JSON.stringify(body) }),
  setLabel: (id: string, body: { label: string; version_id: string }) =>
    request<{ ok: boolean }>(`/v1/prompts/${id}/labels`, { method: "POST", body: JSON.stringify(body) }),
  runPrompt: (id: string, body: { inputs: Record<string, string>; model?: string; version_id?: string }) =>
    request<PromptRunResult>(`/v1/prompts/${id}/run`, { method: "POST", body: JSON.stringify(body) }),
  compareVersions: (id: string, body: { inputs: Record<string, string>; version_a?: string; version_b?: string; model?: string }) =>
    request<{ a: PromptRunResult; b: PromptRunResult; identical: boolean; delta: Record<string, number> }>(
      `/v1/prompts/${id}/ab`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // --- datasets & experiments ---
  datasets: () => request<{ items: Dataset[] }>("/v1/datasets"),
  createDataset: (body: { name: string; description?: string }) =>
    request<Dataset>("/v1/datasets", { method: "POST", body: JSON.stringify(body) }),
  datasetItems: (id: string) => request<{ items: DatasetItem[] }>(`/v1/datasets/${id}/items`),
  addDatasetItem: (id: string, body: { input: unknown; expected?: unknown }) =>
    request<{ id: string }>(`/v1/datasets/${id}/items`, { method: "POST", body: JSON.stringify(body) }),
  runExperiment: (id: string, body: { model?: string; prompt_version_id?: string; limit?: number }) =>
    request<{ experiment_id: string; summary: Record<string, unknown> }>(`/v1/datasets/${id}/run`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  experiments: (datasetId?: string) =>
    request<{ items: Experiment[] }>(`/v1/experiments${qs(datasetId ? { dataset_id: datasetId } : {})}`),
  compareExperiments: (a: string, b: string) =>
    request<{ paired_items: number; verdict: string; stats: Record<string, number> }>(
      `/v1/experiments/compare${qs({ a, b })}`,
    ),

  // --- alert channels ---
  createChannel: (body: { kind: string; name: string; config: Record<string, unknown> }) =>
    request<Channel>("/v1/channels", { method: "POST", body: JSON.stringify(body) }),
  testChannel: (id: string) => request<{ ok: boolean; error?: string }>(`/v1/channels/${id}/test`, { method: "POST" }),
  deleteChannel: (id: string) => request<void>(`/v1/channels/${id}`, { method: "DELETE" }),

  demo: (traces = 3) => request<{ queued: boolean; traces: number; spans: number }>("/v1/demo/generate", { method: "POST", body: JSON.stringify({ traces }) }),
  compare: (body: { prompt: string; models: string[] }) => request<{ results: { model: string; output: string; latency_ms: number; cost_usd: number; mocked: boolean; error: string }[] }>("/v1/playground/compare", { method: "POST", body: JSON.stringify(body) }),
};

export function streamUrl(types = "span,alert,score"): string {
  const token = accessToken ?? "";
  return `${BASE}/v1/stream?types=${encodeURIComponent(types)}&token=${encodeURIComponent(token)}`;
}
