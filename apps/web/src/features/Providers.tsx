/** Providers: what PULSE can talk to, and which models each one actually serves. */
import { useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  Dot,
  EmptyState,
  ErrorState,
  Input,
  Panel,
  PanelHeader,
  Skeleton,
  useToast,
} from "../components/ui";
import { useProviderModels, useProviders, useRefreshProviders, useTestProvider } from "../lib/useProviders";
import { useVersion } from "../lib/queries";
import type { ProviderInfo } from "../lib/api";
import { ms, num, usd } from "../lib/format";

function StatusDotFor({ provider }: { provider: ProviderInfo }) {
  if (!provider.configured) return <Dot color="var(--color-ink-3)" />;
  if (provider.kind === "local") {
    return <Dot color={provider.reachable ? "var(--color-ok)" : "var(--color-warn)"} />;
  }
  return <Dot color={provider.reachable === false ? "var(--color-err)" : "var(--color-ok)"} />;
}

function statusLabel(provider: ProviderInfo): string {
  if (provider.id === "mock") return "always available";
  if (provider.id === "custom" && !provider.base_url) return "set a base URL";
  if (!provider.configured) return provider.credential_env ? "needs credential" : "not configured";
  if (provider.kind === "local") return provider.reachable ? "running" : "not detected";
  return provider.reachable === false ? "unreachable" : "reachable";
}

export function ProvidersPage() {
  const providers = useProviders();
  const version = useVersion();
  const refresh = useRefreshProviders();
  const test = useTestProvider();
  const { push } = useToast();
  const [open, setOpen] = useState<string | null>(null);
  const [tested, setTested] = useState<Record<string, { ok: boolean; text: string }>>({});
  const [modelDraft, setModelDraft] = useState<Record<string, string>>({});

  const items = providers.data?.items ?? [];
  const active = providers.data?.active ?? version.data?.provider?.active ?? "mock";
  const localItems = items.filter((p) => p.kind === "local" && p.id !== "mock");
  const mockItem = items.find((p) => p.id === "mock");
  const cloudItems = items.filter((p) => p.kind === "cloud");

  const runTest = async (provider: ProviderInfo) => {
    const model = modelDraft[provider.id] || provider.default_models[0] || "";
    if (!model) {
      push({ title: "Pick a model first", tone: "err", detail: "Open the row to load its models." });
      return;
    }
    const result = await test.mutateAsync({ id: provider.id, model });
    setTested((prev) => ({
      ...prev,
      [provider.id]: {
        ok: result.ok,
        text: result.ok
          ? `${ms(result.latency_ms ?? 0)} · ${num(result.input_tokens ?? 0)} in / ${num(result.output_tokens ?? 0)} out · ${result.output?.slice(0, 60) ?? ""}`
          : result.error ?? "failed",
      },
    }));
  };

  return (
    <Screen>
      <CompactHeader
        title="Providers"
        subtitle={
          providers.data
            ? `${items.filter((p) => p.configured).length} configured · ${items.length} supported · active: ${active}`
            : "loading"
        }
        actions={
          <>
            <Button onClick={() => refresh.mutate()} disabled={refresh.isPending}>
              {refresh.isPending ? "Probing…" : "Re-probe"}
            </Button>
            <Button
              variant="ghost"
              onClick={() => providers.refetch()}
              disabled={providers.isFetching}
            >
              Refresh
            </Button>
          </>
        }
      />

      {providers.isError ? (
        <ErrorState error={providers.error as Error} onRetry={() => providers.refetch()} />
      ) : null}

      <Panel className="mb-2 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={providers.data?.mocked ? "warn" : "ok"}>
            {providers.data?.mocked ? "mock active" : `${active} active`}
          </Badge>
          <span className="text-[12px] text-[var(--color-ink-2)]">{providers.data?.reason}</span>
          {mockItem ? <Badge>mock ready</Badge> : null}
          <span className="ml-auto font-mono text-[10.5px] text-[var(--color-ink-3)]">
            semconv {version.data?.semconv_genai ?? "—"}
          </span>
        </div>
        <p className="mt-2 text-[11.5px] leading-relaxed text-[var(--color-ink-3)]">
          Resolution order: a configured cloud credential, then a reachable local runtime, then the
          deterministic mock. Local runtimes are probed, never assumed — start Ollama, vLLM, LM Studio
          or llama.cpp and hit re-probe.
        </p>
      </Panel>

      <Panel className="mb-2 overflow-hidden">
        <PanelHeader
          title="Local runtimes"
          subtitle="no credential required · probed on refresh"
          actions={<Badge tone={localItems.some((p) => p.reachable) ? "ok" : "neutral"}>
            {localItems.filter((p) => p.reachable).length} running
          </Badge>}
        />
        <div className="grid gap-px bg-[var(--color-line)] sm:grid-cols-2 xl:grid-cols-3">
          {localItems.map((provider) => (
            <div key={provider.id} className="bg-[var(--color-surface-1)] p-3">
              <div className="flex items-center gap-2">
                <StatusDotFor provider={provider} />
                <span className="truncate text-[12.5px] font-medium">{provider.label}</span>
                <Badge className="ml-auto">{provider.protocol}</Badge>
              </div>
              <div className="mt-1 truncate font-mono text-[10.5px] text-[var(--color-ink-3)]" title={provider.base_url}>
                {provider.base_url || (provider.id === "mock" ? "in-process, no endpoint" : "—")}
              </div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[11px]">
                <span className="whitespace-nowrap text-[var(--color-ink-2)]">
                  {statusLabel(provider)}
                </span>
                {provider.notes ? (
                  <span className="min-w-0 flex-1 truncate text-[var(--color-ink-3)]" title={provider.notes}>
                    {provider.notes}
                  </span>
                ) : null}
              </div>
              <div className="mt-2 flex items-center gap-1.5">
                <Button onClick={() => setOpen(open === provider.id ? null : provider.id)}>
                  {open === provider.id ? "Hide models" : "Models"}
                </Button>
                <Button onClick={() => runTest(provider)} disabled={test.isPending || !provider.configured}>
                  Test
                </Button>
              </div>
              {open === provider.id ? (
                <ProviderModels
                  provider={provider}
                  onPick={(model) => setModelDraft((prev) => ({ ...prev, [provider.id]: model }))}
                  picked={modelDraft[provider.id]}
                />
              ) : null}
              {tested[provider.id] ? (
                <div
                  className="mt-2 rounded-[4px] border px-2 py-1 font-mono text-[10.5px]"
                  style={{
                    borderColor: tested[provider.id].ok
                      ? "color-mix(in oklab, var(--color-ok) 35%, transparent)"
                      : "color-mix(in oklab, var(--color-err) 35%, transparent)",
                    color: tested[provider.id].ok ? "var(--color-ok)" : "var(--color-err)",
                  }}
                >
                  {tested[provider.id].text}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </Panel>

      <Panel className="overflow-hidden">
        <PanelHeader title="Cloud providers" subtitle="a provider is used only when its credential is present" />
        {providers.isLoading ? (
          <div className="p-3">
            <Skeleton className="h-32 w-full" />
          </div>
        ) : (
          <table className="w-full">
            <thead>
              <tr className="label">
                <th className="px-3 py-1.5 text-left">provider</th>
                <th className="px-3 py-1.5 text-left">status</th>
                <th className="px-3 py-1.5 text-left">endpoint</th>
                <th className="px-3 py-1.5 text-left">credential</th>
                <th className="px-3 py-1.5 text-left">capabilities</th>
                <th className="px-3 py-1.5" />
              </tr>
            </thead>
            <tbody>
              {cloudItems.map((provider) => (
                <>
                  <tr key={provider.id} className="border-t border-[var(--color-line)] hover:bg-[var(--color-surface-2)]">
                    <td className="px-3 py-1.5">
                      <span className="flex items-center gap-2">
                        <StatusDotFor provider={provider} />
                        <span className="text-[12px]">{provider.label}</span>
                        {provider.id === active ? <Badge tone="signal">active</Badge> : null}
                      </span>
                    </td>
                    <td className="px-3 py-1.5 text-[11.5px] text-[var(--color-ink-2)]">{statusLabel(provider)}</td>
                    <td className="max-w-[240px] truncate px-3 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">
                      {provider.base_url || "—"}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">
                      {provider.credential_env || "—"}
                    </td>
                    <td className="px-3 py-1.5">
                      <span className="flex flex-wrap gap-1">
                        {provider.capabilities.slice(0, 4).map((cap) => (
                          <Badge key={cap}>{cap}</Badge>
                        ))}
                      </span>
                    </td>
                    <td className="px-3 py-1.5 text-right">
                      <Button
                        onClick={() => setOpen(open === provider.id ? null : provider.id)}
                        disabled={!provider.configured}
                      >
                        {open === provider.id ? "Hide" : "Models"}
                      </Button>
                    </td>
                  </tr>
                  {open === provider.id ? (
                    <tr key={`${provider.id}-models`} className="border-t border-[var(--color-line)] bg-[var(--color-surface-0)]">
                      <td colSpan={6} className="px-3 py-2">
                        <ProviderModels
                          provider={provider}
                          onPick={(model) => setModelDraft((prev) => ({ ...prev, [provider.id]: model }))}
                          picked={modelDraft[provider.id]}
                        />
                        <div className="mt-2 flex items-center gap-2">
                          <Button onClick={() => runTest(provider)} disabled={test.isPending}>
                            Send a test completion
                          </Button>
                          {tested[provider.id] ? (
                            <span
                              className="font-mono text-[10.5px]"
                              style={{ color: tested[provider.id].ok ? "var(--color-ok)" : "var(--color-err)" }}
                            >
                              {tested[provider.id].text}
                            </span>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ) : null}
                </>
              ))}
            </tbody>
          </table>
        )}
      </Panel>

      {!items.length && !providers.isLoading ? (
        <EmptyState
          title="No providers reported"
          hint="The API did not return a catalogue. Check /v1/providers and the API logs."
        />
      ) : null}

      <p className="mt-2 font-mono text-[10px] text-[var(--color-ink-3)]">
        prices are per 1M tokens · self-hosted runtimes are billed at zero · unknown models are stored with
        zero cost and flagged, never guessed
      </p>
    </Screen>
  );
}

function ProviderModels({
  provider,
  onPick,
  picked,
}: {
  provider: ProviderInfo;
  onPick: (model: string) => void;
  picked?: string;
}) {
  const models = useProviderModels(provider.id);
  const list = models.data?.models ?? provider.default_models;

  return (
    <div className="mt-2">
      <div className="flex items-center gap-2">
        <span className="label">models</span>
        <span className="font-mono text-[10.5px] text-[var(--color-ink-3)]">
          {models.isLoading ? "discovering…" : `${list.length} found`}
          {models.data?.took_ms ? ` · ${models.data.took_ms}ms` : ""}
        </span>
        <Input
          value={picked ?? ""}
          onChange={(event) => onPick(event.target.value)}
          placeholder="or type a model id"
          className="ml-auto h-6 w-[200px] py-0 text-[11px]"
          aria-label={`Model for ${provider.label}`}
        />
      </div>
      <div className="mt-1.5 flex flex-wrap gap-1">
        {list.slice(0, 24).map((model) => (
          <button
            key={model}
            onClick={() => onPick(model)}
            className={`rounded-[4px] border px-1.5 py-0.5 font-mono text-[10.5px] transition-colors ${
              picked === model
                ? "border-[var(--color-signal)] bg-[var(--color-signal-soft)] text-[var(--color-ink)]"
                : "border-[var(--color-line-strong)] text-[var(--color-ink-2)] hover:text-[var(--color-ink)]"
            }`}
          >
            {model}
          </button>
        ))}
        {!list.length ? (
          <span className="text-[11px] text-[var(--color-ink-3)]">
            no models reported — type one above
          </span>
        ) : null}
      </div>
    </div>
  );
}
