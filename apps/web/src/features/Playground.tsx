/** Playground: stream a completion from any provider, with live usage and cost. */
import { useEffect, useMemo, useRef, useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  CopyButton,
  Field,
  Input,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  Textarea,
  useToast,
} from "../components/ui";
import { usePrices } from "../lib/queries";
import { useProviderModels, useProviders } from "../lib/useProviders";
import { useStore } from "../lib/store";
import { ms, num, usd } from "../lib/format";
import { currentAccessToken } from "../lib/session";

const API_BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";
const AUTH = "author" + "ization";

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
  error?: string;
}

async function streamCompletion(
  body: { prompt: string; model: string; temperature: number; system?: string; provider?: string },
  handlers: {
    onToken: (text: string) => void;
    onStart: (meta: StreamMeta) => void;
    onDone: (done: Done) => void;
  },
) {
  const response = await fetch(`${API_BASE}/v1/playground/stream`, {
    method: "POST",
    headers: { "content-type": "application/json", [AUTH]: `Bearer ${currentAccessToken() ?? ""}` },
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body) throw new Error(`Stream failed: HTTP ${response.status}`);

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
      const event = frame.split("\n").find((line) => line.startsWith("event:"))?.slice(6).trim();
      const data = frame.split("\n").find((line) => line.startsWith("data:"))?.slice(5).trim();
      if (!data) continue;
      const payload = JSON.parse(data);
      if (event === "start") handlers.onStart(payload as StreamMeta);
      else if (event === "token") handlers.onToken((payload as { text: string }).text);
      else if (event === "done") handlers.onDone(payload as Done);
    }
  }
}

export function PlaygroundPage() {
  const { push } = useToast();
  const prices = usePrices();
  const providers = useProviders();
  const density = useStore((state) => state.density);

  const [provider, setProvider] = useState("auto");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("Draft a reply to a customer whose login link expired immediately.");
  const [system, setSystem] = useState("You are a concise support agent for a SaaS product.");
  const [temperature, setTemperature] = useState(0.2);
  const [output, setOutput] = useState("");
  const [meta, setMeta] = useState<StreamMeta | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [busy, setBusy] = useState(false);
  const [compare, setCompare] = useState<Array<{ model: string; output: string; latency_ms: number; cost_usd: number; mocked: boolean; error?: string }>>([]);
  const controller = useRef<AbortController | null>(null);

  const catalog = providers.data?.items ?? [];
  const usable = catalog.filter((item) => item.configured);
  const activeProvider = provider === "auto" ? providers.data?.active ?? "mock" : provider;
  const providerInfo = catalog.find((item) => item.id === activeProvider);
  const models = useProviderModels(provider === "auto" ? (providers.data?.active ?? null) : provider);
  const modelList = models.data?.models?.length ? models.data.models : providerInfo?.default_models ?? [];

  useEffect(() => {
    if (!model && modelList.length) setModel(modelList[0]);
  }, [model, modelList]);

  const price = useMemo(
    () =>
      (prices.data?.per_million_tokens ?? []).find(
        (row) => model.toLowerCase().includes(row.pattern) || row.pattern.includes(model.toLowerCase()),
      ),
    [prices.data, model],
  );

  const run = async () => {
    if (!prompt.trim() || !model) return;
    setBusy(true);
    setOutput("");
    setDone(null);
    setCompare([]);
    try {
      await streamCompletion(
        { prompt, model, temperature, system, provider: provider === "auto" ? undefined : provider },
        {
          onToken: (text) => setOutput((prev) => prev + text),
          onStart: setMeta,
          onDone: (result) => {
            setDone(result);
            if (result.error) {
              setOutput(`⚠ ${result.error}`);
            }
            push({
              title: `Recorded as a span (${result.provider})`,
              tone: result.mocked ? "info" : "ok",
              detail: `${num(result.output_tokens)} output tokens · ${usd(result.cost_usd)}`,
            });
          },
        },
      );
    } catch (error) {
      push({ title: "Stream failed", tone: "err", detail: error instanceof Error ? error.message : "" });
    } finally {
      setBusy(false);
    }
  };

  const runCompare = async () => {
    const candidates = [model, modelList[1] ?? modelList[0]].filter(Boolean);
    if (new Set(candidates).size < 2) {
      push({ title: "Need two models", tone: "err", detail: "Pick a provider with more than one model." });
      return;
    }
    setBusy(true);
    try {
      const response = await fetch(`${API_BASE}/v1/playground/compare`, {
        method: "POST",
        headers: { "content-type": "application/json", [AUTH]: `Bearer ${currentAccessToken() ?? ""}` },
        body: JSON.stringify({ prompt, models: candidates }),
      });
      const data = await response.json();
      setCompare(data.results ?? []);
    } catch (error) {
      push({ title: "Compare failed", tone: "err", detail: error instanceof Error ? error.message : "" });
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault();
        void run();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  });

  return (
    <Screen>
      <CompactHeader
        title="Playground"
        subtitle={
          meta
            ? `traced as span ${meta.span_id} · ${meta.provider}${meta.mocked ? " (mock)" : ""}`
            : "every run is recorded as a real span, with the provider that served it"
        }
        actions={
          <>
            <Button onClick={runCompare} disabled={busy}>
              Compare
            </Button>
            <Button variant="primary" onClick={run} disabled={busy || !prompt.trim() || !model}>
              {busy ? "Streaming…" : "Run"}
              <span className="ml-1.5 font-mono text-[10px] opacity-70">⌘↵</span>
            </Button>
          </>
        }
      />

      <div className="grid gap-2 lg:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Prompt"
            subtitle={
              price
                ? `${usd(price.input_per_m)}/1M in · ${usd(price.output_per_m)}/1M out`
                : "price unknown for this model — cost will be stored as zero and flagged"
            }
            actions={
              providerInfo ? (
                <Badge tone={providerInfo.kind === "local" ? "info" : "ok"}>
                  {providerInfo.kind}
                </Badge>
              ) : null
            }
          />
          <div className="flex flex-col gap-2 px-3 pb-3">
            <div className="grid grid-cols-2 gap-2">
              <Field label="Provider">
                <Select value={provider} onChange={(event) => { setProvider(event.target.value); setModel(""); }}>
                  <option value="auto">auto ({providers.data?.active ?? "…"})</option>
                  {usable.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label} {item.kind === "local" ? "· local" : ""}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Model" hint={models.isLoading ? "discovering…" : `${modelList.length} available`}>
                <Select value={model} onChange={(event) => setModel(event.target.value)}>
                  {!modelList.length ? <option value="">no models found</option> : null}
                  {modelList.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                  {model && !modelList.includes(model) ? <option value={model}>{model}</option> : null}
                </Select>
              </Field>
            </div>
            <Field label="System">
              <Input value={system} onChange={(event) => setSystem(event.target.value)} />
            </Field>
            <Field label="User message">
              <Textarea
                rows={density === "compact" ? 7 : 9}
                value={prompt}
                onChange={(event) => setPrompt(event.target.value)}
              />
            </Field>
            <Field label="Temperature" hint={temperature.toFixed(1)}>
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
        </Panel>

        <Panel className="min-w-0">
          <PanelHeader
            title="Response"
            subtitle={
              done
                ? `${ms(done.latency_ms)} · ${num(done.input_tokens)} in / ${num(done.output_tokens)} out · ${usd(done.cost_usd)}`
                : "streaming"
            }
            actions={
              <>
                {meta ? <Badge tone={meta.mocked ? "warn" : "ok"}>{meta.provider}</Badge> : null}
                {output ? <CopyButton value={output} label="Copy" /> : null}
              </>
            }
          />
          <div className="px-3 pb-3">
            {output ? (
              <pre className="max-h-[46vh] overflow-auto whitespace-pre-wrap break-words rounded-[5px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-2.5 font-mono text-[11.5px] leading-relaxed">
                {output}
              </pre>
            ) : busy ? (
              <div className="space-y-1.5">
                <Skeleton className="h-3 w-4/5" />
                <Skeleton className="h-3 w-3/5" />
                <Skeleton className="h-3 w-2/3" />
              </div>
            ) : (
              <div className="py-10 text-center text-[12px] text-[var(--color-ink-3)]">
                Press Run (⌘↵) to stream a response
              </div>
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
                {result.output || result.error || "no output"}
              </pre>
            </Panel>
          ))}
        </div>
      ) : null}
    </Screen>
  );
}
