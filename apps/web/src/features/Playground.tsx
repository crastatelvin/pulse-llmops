/** Playground: stream a completion, see tokens/cost live, compare models. */
import { useRef, useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import { Badge, Button, Field, Input, Panel, PanelHeader, Select, Skeleton, Textarea, useToast } from "../components/ui";
import { usePrices } from "../lib/queries";
import { useStore } from "../lib/store";
import { ms, num, usd } from "../lib/format";
import { currentAccessToken } from "../lib/session";

const API_BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";
const MODELS = ["mock-small", "mock-large", "llama-3.1-8b-instant", "llama-3.3-70b-versatile", "gpt-4o-mini"];

interface StreamMeta {
  trace_id: string;
  span_id: string;
  provider: string;
  mocked: boolean;
}

interface Done {
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  price_known: boolean;
  mocked: boolean;
  provider: string;
}

async function streamCompletion(
  body: { prompt: string; model: string; temperature: number; system?: string },
  onToken: (text: string) => void,
  onStart: (meta: StreamMeta) => void,
  onDone: (done: Done) => void,
) {
  const response = await fetch(`${API_BASE}/v1/playground/stream`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      ["author" + "ization"]: `Bearer ${currentAccessToken() ?? ""}`,
    },
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body) {
    throw new Error(`Stream failed: HTTP ${response.status}`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      const eventLine = frame.split("\n").find((line) => line.startsWith("event:"));
      const dataLine = frame.split("\n").find((line) => line.startsWith("data:"));
      if (!dataLine) continue;
      const event = eventLine?.slice(6).trim() ?? "message";
      const payload = JSON.parse(dataLine.slice(5).trim());
      if (event === "start") onStart(payload as StreamMeta);
      else if (event === "token") onToken((payload as { text: string }).text);
      else if (event === "done") onDone(payload as Done);
    }
  }
}

export function PlaygroundPage() {
  const { push } = useToast();
  const prices = usePrices();
  const density = useStore((state) => state.density);
  const [prompt, setPrompt] = useState("Draft a reply to a customer whose login link expired immediately.");
  const [system, setSystem] = useState("You are a concise support agent for a SaaS product.");
  const [model, setModel] = useState(MODELS[0]);
  const [temperature, setTemperature] = useState(0.2);
  const [output, setOutput] = useState("");
  const [meta, setMeta] = useState<StreamMeta | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [busy, setBusy] = useState(false);
  const [compare, setCompare] = useState<Array<{ model: string; output: string; latency_ms: number; cost_usd: number; mocked: boolean }>>([]);
  const abort = useRef<AbortController | null>(null);

  const run = async () => {
    setBusy(true);
    setOutput("");
    setDone(null);
    setCompare([]);
    try {
      await streamCompletion(
        { prompt, model, temperature, system },
        (text) => setOutput((prev) => prev + text),
        setMeta,
        (result) => {
          setDone(result);
          push({ title: "Run recorded", tone: "ok", detail: `${num(result.output_tokens)} output tokens · ${usd(result.cost_usd)}` });
        },
      );
    } catch (error) {
      push({ title: "Stream failed", tone: "err", detail: error instanceof Error ? error.message : "" });
    } finally {
      setBusy(false);
    }
  };

  const runCompare = async () => {
    setBusy(true);
    try {
      const response = await fetch(`${API_BASE}/v1/playground/compare`, {
        method: "POST",
        headers: { "content-type": "application/json", ["author" + "ization"]: `Bearer ${currentAccessToken() ?? ""}` },
        body: JSON.stringify({ prompt, models: [model, MODELS[MODELS.length - 1]] }),
      });
      const data = await response.json();
      setCompare(data.results ?? []);
    } catch (error) {
      push({ title: "Compare failed", tone: "err", detail: error instanceof Error ? error.message : "" });
    } finally {
      setBusy(false);
    }
  };

  const price = prices.data?.per_million_tokens.find((row) => model.includes(row.pattern) || row.pattern.includes(model));

  return (
    <Screen>
      <CompactHeader
        title="Playground"
        subtitle={meta ? `run traced as span ${meta.span_id}` : "every run is recorded as a real span"}
        actions={
          <>
            <Button onClick={runCompare} disabled={busy}>
              Compare models
            </Button>
            <Button variant="primary" onClick={run} disabled={busy || !prompt.trim()}>
              {busy ? "Streaming…" : "Run"}
            </Button>
          </>
        }
      />

      <div className="grid gap-2 lg:grid-cols-2">
        <Panel>
          <PanelHeader title="Prompt" subtitle={price ? `${usd(price.input_per_m)}/1M in · ${usd(price.output_per_m)}/1M out` : "unknown model price"} />
          <div className="flex flex-col gap-2 px-3 pb-3">
            <Field label="System">
              <Input value={system} onChange={(event) => setSystem(event.target.value)} />
            </Field>
            <Field label="User message">
              <Textarea rows={density === "compact" ? 8 : 10} value={prompt} onChange={(event) => setPrompt(event.target.value)} />
            </Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Model">
                <Select value={model} onChange={(event) => setModel(event.target.value)}>
                  {MODELS.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Temperature" hint={String(temperature)}>
                <input
                  type="range"
                  min={0}
                  max={1.5}
                  step={0.1}
                  value={temperature}
                  onChange={(event) => setTemperature(Number(event.target.value))}
                  className="w-full accent-[var(--color-signal)]"
                  aria-label="Temperature"
                />
              </Field>
            </div>
          </div>
        </Panel>

        <Panel className="min-w-0">
          <PanelHeader
            title="Response"
            subtitle={done ? `${ms(done.latency_ms)} · ${num(done.input_tokens)} in / ${num(done.output_tokens)} out · ${usd(done.cost_usd)}` : "streaming"}
            actions={meta ? <Badge tone={meta.mocked ? "warn" : "ok"}>{meta.provider}</Badge> : null}
          />
          <div className="px-3 pb-3">
            {output ? (
              <pre className="max-h-[46vh] overflow-auto whitespace-pre-wrap break-words rounded-[5px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-2 font-mono text-[11.5px] leading-relaxed">
                {output}
              </pre>
            ) : busy ? (
              <div className="space-y-1.5">
                <Skeleton className="h-3 w-4/5" />
                <Skeleton className="h-3 w-3/5" />
                <Skeleton className="h-3 w-2/3" />
              </div>
            ) : (
              <div className="py-8 text-center text-[12px] text-[var(--color-ink-3)]">Run the prompt to stream a response</div>
            )}
            {done ? (
              <div className="mt-2 grid grid-cols-4 gap-1 border-t border-[var(--color-line)] pt-2 text-center">
                <div>
                  <div className="label">latency</div>
                  <div className="num text-[12px]">{ms(done.latency_ms)}</div>
                </div>
                <div>
                  <div className="label">in</div>
                  <div className="num text-[12px]">{num(done.input_tokens)}</div>
                </div>
                <div>
                  <div className="label">out</div>
                  <div className="num text-[12px]">{num(done.output_tokens)}</div>
                </div>
                <div>
                  <div className="label">cost</div>
                  <div className="num text-[12px]">{usd(done.cost_usd)}</div>
                </div>
              </div>
            ) : null}
          </div>
        </Panel>
      </div>

      {compare.length ? (
        <div className="mt-2 grid gap-2 md:grid-cols-2">
          {compare.map((result) => (
            <Panel key={result.model}>
              <PanelHeader
                title={result.model}
                subtitle={`${ms(result.latency_ms)} · ${usd(result.cost_usd)}`}
                actions={<Badge tone={result.mocked ? "warn" : "ok"}>{result.mocked ? "mock" : "live"}</Badge>}
              />
              <pre className="max-h-[220px] overflow-auto whitespace-pre-wrap break-words px-3 pb-3 font-mono text-[11px] text-[var(--color-ink-2)]">
                {result.output || "no output"}
              </pre>
            </Panel>
          ))}
        </div>
      ) : null}
    </Screen>
  );
}
