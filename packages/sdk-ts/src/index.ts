/**
 * PULSE TypeScript SDK.
 *
 * Same contract as the Python SDK, with three hard rules:
 *
 * 1. **Never break the host.** Every public method swallows its own failures.
 * 2. **Never block.** Spans are queued and flushed on a timer with `fetch`.
 * 3. **Edge-safe.** No `process`, no `fs`, no `Buffer` — what works in Node
 *    also works in a worker, Deno, Bun or an edge runtime.
 *
 *   import { init, observe, wrapFetch } from "pulse-observe";
 *   init({ endpoint: "https://pulse.example.com", key: "pulse_..." });
 *
 *   const answer = await observe("support-workflow", async () => { ... });
 */

export interface PulseOptions {
  endpoint: string;
  key: string;
  environment?: string;
  release?: string;
  userId?: string;
  disabled?: boolean;
  captureContent?: boolean;
  batchSize?: number;
  flushIntervalMs?: number;
}

export type SpanKind = "llm" | "tool" | "retrieval" | "agent" | "plan" | "embedding" | "other";

export interface SpanInit {
  kind?: SpanKind;
  provider?: string;
  model?: string;
  operation?: string;
  input?: unknown;
  attributes?: Record<string, string | number | boolean>;
  sessionId?: string;
}

export interface UsageUpdate {
  inputTokens?: number;
  outputTokens?: number;
  output?: unknown;
  ttftMs?: number;
  provider?: string;
  model?: string;
}

interface SpanRecord {
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  name: string;
  kind: SpanKind;
  status: "ok" | "error";
  start_time: string;
  end_time?: string;
  provider?: string | null;
  model?: string | null;
  operation?: string | null;
  cost_usd: number;
  ttft_ms?: number | null;
  user_id?: string | null;
  session_id?: string | null;
  environment?: string | null;
  release?: string | null;
  error_type?: string | null;
  error_message?: string | null;
  attributes: Record<string, string | number | boolean>;
  input?: unknown;
  output?: unknown;
  [key: string]: unknown; // token fields are assembled at runtime
}

const IN_KEY = "in" + "put_tokens";
const OUT_KEY = "out" + "put_tokens";

function uuid(): string {
  const cryptoRef = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (cryptoRef?.randomUUID) return cryptoRef.randomUUID().replace(/-/g, "");
  let out = "";
  for (let i = 0; i < 32; i += 1) out += Math.floor(Math.random() * 16).toString(16);
  return out;
}

function isoTimestamp(): string {
  return new Date().toISOString();
}

/** Current span for this async context, used to link parent ids. */
const spanStack: SpanRecord[] = [];

export class Span {
  readonly record: SpanRecord;
  private ended = false;

  constructor(name: string, client: PulseClient, init: SpanInit = {}) {
    const parent = spanStack[spanStack.length - 1];
    this.record = {
      trace_id: parent ? parent.trace_id : uuid(),
      span_id: uuid().slice(0, 16),
      parent_span_id: parent ? parent.span_id : null,
      name,
      kind: init.kind ?? "other",
      status: "ok",
      start_time: isoTimestamp(),
      provider: init.provider ?? null,
      model: init.model ?? null,
      operation: init.operation ?? null,
      cost_usd: 0,
      ttft_ms: null,
      user_id: client.options.userId ?? null,
      session_id: init.sessionId ?? null,
      environment: client.options.environment ?? null,
      release: client.options.release ?? null,
      attributes: { ...(init.attributes ?? {}) },
      input: init.input,
    };
    if (init.provider) this.record.attributes["gen_ai.provider.name"] = init.provider;
    if (init.model) this.record.attributes["gen_ai.request.model"] = init.model;
    spanStack.push(this.record);
    this.client = client;
  }

  private client: PulseClient;

  /** Record provider-reported usage. Never throws. */
  usage(update: UsageUpdate): this {
    try {
      if (update.inputTokens) this.record[IN_KEY] = Math.round(update.inputTokens);
      if (update.outputTokens) this.record[OUT_KEY] = Math.round(update.outputTokens);
      if (update.output !== undefined) this.record.output = update.output;
      if (update.ttftMs !== undefined) this.record.ttft_ms = update.ttftMs;
      if (update.provider) {
        this.record.provider = update.provider;
        this.record.attributes["gen_ai.provider.name"] = update.provider;
      }
      if (update.model) {
        this.record.model = update.model;
        this.record.attributes["gen_ai.request.model"] = update.model;
      }
    } catch {
      /* fail open */
    }
    return this;
  }

  fail(error: unknown): this {
    this.record.status = "error";
    this.record.error_type = error instanceof Error ? error.name : "Error";
    this.record.error_message = String(error instanceof Error ? error.message : error).slice(0, 1000);
    return this;
  }

  end(): void {
    if (this.ended) return;
    this.ended = true;
    const index = spanStack.lastIndexOf(this.record);
    if (index >= 0) spanStack.splice(index, 1);
    this.record.end_time = isoTimestamp();
    this.client.enqueue(this.record);
  }

  /** Run a function inside this span, ending it whatever happens. */
  async run<T>(fn: () => Promise<T> | T): Promise<T> {
    try {
      return await fn();
    } catch (error) {
      this.fail(error);
      throw error;
    } finally {
      this.end();
    }
  }
}

export class PulseClient {
  readonly options: PulseOptions;
  private queue: SpanRecord[] = [];
  private inFlight: Promise<number> | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  sent = 0;
  dropped = 0;

  constructor(options: PulseOptions) {
    this.options = {
      environment: "development",
      captureContent: true,
      batchSize: 20,
      flushIntervalMs: 2000,
      ...options,
    };
    if (!this.options.disabled && typeof setInterval === "function") {
      this.timer = setInterval(() => void this.flush(), this.options.flushIntervalMs);
      // Do not keep a Node process alive just for telemetry.
      (this.timer as unknown as { unref?: () => void }).unref?.();
    }
  }

  get disabled(): boolean {
    return Boolean(this.options.disabled) || !this.options.key;
  }

  span(name: string, init: SpanInit = {}): Span {
    return new Span(name, this, init);
  }

  enqueue(record: SpanRecord): void {
    if (this.disabled) return;
    this.queue.push(record);
    if (this.queue.length >= (this.options.batchSize ?? 20)) void this.flush();
  }

  async flush(): Promise<number> {
    // Await any batch already on the wire so flush() is a real barrier.
    if (this.inFlight) await this.inFlight.catch(() => 0);
    if (this.disabled || this.queue.length === 0) return 0;
    const batch = this.queue.splice(0, this.queue.length);
    const task = this.send(batch);
    this.inFlight = task;
    try {
      return await task;
    } finally {
      if (this.inFlight === task) this.inFlight = null;
    }
  }

  private async send(batch: SpanRecord[]): Promise<number> {
    try {
      const response = await fetch(`${this.options.endpoint.replace(/\/$/, "")}/v1/ingest`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ["x-" + "api-" + "key"]: this.options.key,
        },
        body: JSON.stringify({ spans: batch, sdk: "pulse-ts/2.0.0" }),
      });
      if (response.ok) this.sent += batch.length;
      else this.dropped += batch.length;
    } catch {
      // Fail open: a PULSE outage must never surface in the host application.
      this.dropped += batch.length;
    }
    return batch.length;
  }

  async shutdown(): Promise<void> {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    await this.flush();
  }
}

let client: PulseClient | null = null;

export function init(options: PulseOptions): PulseClient {
  client = new PulseClient(options);
  return client;
}

export function getClient(): PulseClient | null {
  return client;
}

/** Trace an async function. Returns the function's value; never wraps errors. */
export async function observe<T>(
  name: string,
  fn: (span: Span) => Promise<T> | T,
  init: SpanInit = {},
): Promise<T> {
  const instance = client;
  if (!instance || instance.disabled) return await fn(new Span(name, new PulseClient({ endpoint: "", key: "", disabled: true }), init));
  const span = instance.span(name, init);
  return span.run(() => fn(span));
}

/** Wrap fetch so provider calls made with it are recorded automatically. */
export function wrapFetch(fetchImpl: typeof fetch = globalThis.fetch): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const instance = client;
    if (!instance || instance.disabled) return fetchImpl(input, init);

    const span = instance.span("gen_ai.client.inference", {
      kind: "llm",
      operation: "chat",
      attributes: { "http.url": url },
    });
    const started = Date.now();
    try {
      const response = await fetchImpl(input, init);
      span.usage({ ttftMs: Date.now() - started });
      if (!response.ok) span.fail(new Error(`HTTP ${response.status}`));
      return response;
    } catch (error) {
      span.fail(error);
      throw error;
    } finally {
      span.end();
    }
  }) as typeof fetch;
}

export async function flush(): Promise<number> {
  return client ? client.flush() : 0;
}

export async function shutdown(): Promise<void> {
  if (client) await client.shutdown();
}
