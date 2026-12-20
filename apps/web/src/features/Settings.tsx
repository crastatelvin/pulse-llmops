/** Settings: capture policy, retention, keys, quickstart, audit. */
import { useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  CopyButton,
  Dialog,
  Field,
  Input,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  Tabs,
  useToast,
} from "../components/ui";
import { api, type Project } from "../lib/api";
import { usePrices, useVersion } from "../lib/queries";
import { useStore } from "../lib/store";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { dayTime, usd } from "../lib/format";

const SNIPPETS = {
  curl: `curl -sS http://127.0.0.1:8080/v1/traces \\
  -H "x-api-key: $PULSE_KEY" \\
  -H "content-type: application/json" \\
  --data-binary @otlp-export.json`,
  python: `from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(
    OTLPSpanExporter(
        endpoint="http://127.0.0.1:8080/v1/traces",
        headers={"x-api-key": "$PULSE_API_KEY\"},
    )
))
trace.set_tracer_provider(provider)`,
  native: `curl -sS http://127.0.0.1:8080/v1/ingest \\
  -H "x-api-key: $PULSE_KEY" -H "content-type: application/json" \\
  -d '{"spans":[{"trace_id":"'$(uuidgen | tr -d -)'",
       "span_id":"'$(uuidgen | tr -d - | cut -c1-16)'",
       "name":"gen_ai.client.inference","kind":"llm",
       "provider":"groq","model":"llama-3.1-8b-instant",
       "input_tokens":412,"output_tokens":128,"duration_ms":820,
       "input":"hello","output":"hi"}]}'`,
};

export function SettingsPage() {
  const session = useStore((state) => state.session);
  const version = useVersion();
  const prices = usePrices();
  const client = useQueryClient();
  const { push } = useToast();
  const [tab, setTab] = useState<"project" | "keys" | "quickstart" | "audit">("project");
  const [snippet, setSnippet] = useState<keyof typeof SNIPPETS>("curl");
  const [issued, setIssued] = useState<string | null>(null);
  const [keyDialog, setKeyDialog] = useState(false);
  const [keyName, setKeyName] = useState("ci-ingest");
  const [keyScopes, setKeyScopes] = useState("read,ingest");

  const projectId = session?.projectId ?? "";
  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api.project(projectId),
    enabled: Boolean(projectId),
  });
  const keys = useQuery({
    queryKey: ["keys", projectId],
    queryFn: () => api.keys(projectId),
    enabled: Boolean(projectId),
  });
  const audit = useQuery({
    queryKey: ["audit", projectId],
    queryFn: () => api.audit(projectId),
    enabled: Boolean(projectId),
  });

  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.updateProject(projectId, body),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["project", projectId] });
      push({ title: "Project updated", tone: "ok" });
    },
  });

  const createKey = useMutation({
    mutationFn: () => api.createKey(projectId, { name: keyName, scopes: keyScopes.split(",").map((s) => s.trim()) }),
    onSuccess: (result) => {
      setIssued(result.plaintext);
      setKeyDialog(false);
      client.invalidateQueries({ queryKey: ["keys", projectId] });
    },
  });

  const revoke = useMutation({
    mutationFn: (id: string) => api.revokeKey(id),
    onSuccess: () => client.invalidateQueries({ queryKey: ["keys", projectId] }),
  });

  const p = project.data as (Project & { stats?: Record<string, number> }) | undefined;

  return (
    <Screen>
      <CompactHeader
        title="Settings"
        subtitle={version.data ? `pulse ${version.data.version} · semconv ${version.data.semconv_genai} · ${version.data.provider.active ?? "no provider"}` : "loading"}
        actions={version.data?.provider.configured ? <Badge tone="ok">provider connected</Badge> : <Badge tone="warn">no provider</Badge>}
      />

      <Tabs
        tabs={[
          { id: "project", label: "Project" },
          { id: "keys", label: "API keys", count: keys.data?.items.length },
          { id: "quickstart", label: "Quickstart" },
          { id: "audit", label: "Audit", count: audit.data?.items.length },
        ]}
        value={tab}
        onChange={setTab}
      />

      {tab === "project" ? (
        <div className="mt-2 grid gap-2 lg:grid-cols-2">
          <Panel>
            <PanelHeader title="Capture & retention" subtitle="applied before anything is persisted" />
            <div className="flex flex-col gap-2.5 px-3 pb-3">
              {project.isLoading ? <Skeleton className="h-40 w-full" /> : null}
              {p ? (
                <>
                  <Field label="Capture mode" hint={p.capture_mode === "none" ? "counts and cost only — prompts are not stored" : undefined}>
                    <Select
                      value={p.capture_mode ?? "full"}
                      onChange={(event) => patch.mutate({ capture_mode: event.target.value })}
                    >
                      <option value="full">full — store prompts and responses</option>
                      <option value="metadata">metadata — no content</option>
                      <option value="none">none — counts and cost only</option>
                    </Select>
                  </Field>
                  <Field label="PII policy">
                    <Select value={p.pii_policy ?? "redact"} onChange={(event) => patch.mutate({ pii_policy: event.target.value })}>
                      <option value="redact">redact — replace matches</option>
                      <option value="hash">hash — stable pseudonyms</option>
                      <option value="off">off — store as-is</option>
                    </Select>
                  </Field>
                  <Field label="Retention (days)">
                    <Input
                      defaultValue={p.retention_days ?? 30}
                      onBlur={(event) => patch.mutate({ retention_days: Number(event.target.value) })}
                    />
                  </Field>
                  <Field label="Budget (USD, optional)">
                    <Input
                      defaultValue={p.budget_usd ?? ""}
                      placeholder="no budget"
                      onBlur={(event) => patch.mutate({ budget_usd: event.target.value ? Number(event.target.value) : null })}
                    />
                  </Field>
                </>
              ) : null}
            </div>
          </Panel>

          <Panel>
            <PanelHeader title="This project" subtitle={p?.slug} />
            <div className="grid grid-cols-2 gap-x-3 gap-y-1 px-3 pb-3 text-[11.5px]">
              <span className="text-[var(--color-ink-3)]">spans stored</span>
              <span className="num text-right">{p?.stats?.spans ?? "—"}</span>
              <span className="text-[var(--color-ink-3)]">traces</span>
              <span className="num text-right">{p?.stats?.traces ?? "—"}</span>
              <span className="text-[var(--color-ink-3)]">cost</span>
              <span className="num text-right">{usd(p?.stats?.cost_usd ?? 0)}</span>
              <span className="text-[var(--color-ink-3)]">provider</span>
              <span className="text-right font-mono">{version.data?.provider.active ?? "—"}</span>
              <span className="text-[var(--color-ink-3)]">reason</span>
              <span className="text-right text-[10.5px]">{version.data?.provider.reason ?? "—"}</span>
            </div>
            <div className="border-t border-[var(--color-line)] px-3 py-2">
              <div className="label mb-1">price table</div>
              <div className="max-h-[160px] overflow-auto">
                <table className="w-full">
                  <tbody>
                    {(prices.data?.per_million_tokens ?? []).slice(0, 12).map((row) => (
                      <tr key={`${row.provider}-${row.pattern}`} className="border-t border-[var(--color-line)]">
                        <td className="py-0.5 font-mono text-[10.5px]">{row.pattern}</td>
                        <td className="py-0.5 text-right font-mono text-[10.5px] text-[var(--color-ink-3)]">{usd(row.input_per_m)}</td>
                        <td className="py-0.5 text-right font-mono text-[10.5px] text-[var(--color-ink-3)]">{usd(row.output_per_m)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </Panel>
        </div>
      ) : null}

      {tab === "keys" ? (
        <Panel className="mt-2 overflow-hidden">
          <PanelHeader title="API keys" subtitle="scoped, hashed at rest, shown once" actions={<Button onClick={() => setKeyDialog(true)}>New key</Button>} />
          {keys.data?.items.length ? (
            <table className="w-full">
              <thead>
                <tr className="label">
                  <th className="px-2 py-1 text-left">name</th>
                  <th className="px-2 py-1 text-left">prefix</th>
                  <th className="px-2 py-1 text-left">scopes</th>
                  <th className="px-2 py-1 text-right">last used</th>
                  <th className="px-2 py-1 text-right">created</th>
                  <th className="px-2 py-1" />
                </tr>
              </thead>
              <tbody>
                {keys.data.items.map((item) => (
                  <tr key={item.id} className="border-t border-[var(--color-line)]">
                    <td className="px-2 py-1.5 text-[12px]">{item.name}</td>
                    <td className="px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">pulse_{item.prefix}_…</td>
                    <td className="px-2 py-1.5">
                      {item.scopes.map((scope) => (
                        <Badge key={scope} className="mr-1">
                          {scope}
                        </Badge>
                      ))}
                    </td>
                    <td className="px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">
                      {item.last_used_at ? dayTime(item.last_used_at) : "never"}
                    </td>
                    <td className="px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">{dayTime(item.created_at)}</td>
                    <td className="px-2 py-1.5 text-right">
                      {item.revoked_at ? (
                        <Badge tone="err">revoked</Badge>
                      ) : (
                        <Button variant="ghost" onClick={() => revoke.mutate(item.id)}>
                          Revoke
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-4 text-[12px] text-[var(--color-ink-3)]">No keys yet.</div>
          )}
        </Panel>
      ) : null}

      {tab === "quickstart" ? (
        <Panel className="mt-2">
          <PanelHeader
            title="Send your first trace"
            subtitle="OTLP/HTTP accepts protobuf or JSON; the native endpoint takes a plain batch"
            actions={
              <div className="flex items-center gap-0.5 rounded-[5px] border border-[var(--color-line)] p-0.5">
                {(Object.keys(SNIPPETS) as Array<keyof typeof SNIPPETS>).map((option) => (
                  <button
                    key={option}
                    onClick={() => setSnippet(option)}
                    aria-pressed={snippet === option}
                    className={`rounded-[3px] px-1.5 py-[3px] text-[11px] ${
                      snippet === option ? "bg-[var(--color-surface-3)] text-[var(--color-ink)]" : "text-[var(--color-ink-3)]"
                    }`}
                  >
                    {option}
                  </button>
                ))}
              </div>
            }
          />
          <div className="px-3 pb-3">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-[11.5px] text-[var(--color-ink-3)]">
                Replace <code className="font-mono">$PULSE_KEY</code> with a key from the API keys tab.
              </span>
              <CopyButton value={SNIPPETS[snippet]} />
            </div>
            <pre className="max-h-[320px] overflow-auto whitespace-pre rounded-[5px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-2 font-mono text-[11px] leading-relaxed text-[var(--color-ink-2)]">
              {SNIPPETS[snippet]}
            </pre>
          </div>
        </Panel>
      ) : null}

      {tab === "audit" ? (
        <Panel className="mt-2 overflow-hidden">
          <PanelHeader title="Audit log" subtitle="every mutation, with actor" />
          {audit.data?.items.length ? (
            <table className="w-full">
              <thead>
                <tr className="label">
                  <th className="px-2 py-1 text-left">action</th>
                  <th className="px-2 py-1 text-left">target</th>
                  <th className="px-2 py-1 text-left">actor</th>
                  <th className="px-2 py-1 text-right">when</th>
                </tr>
              </thead>
              <tbody>
                {audit.data.items.map((entry) => (
                  <tr key={entry.id} className="border-t border-[var(--color-line)]">
                    <td className="px-2 py-1.5 font-mono text-[11px]">{entry.action}</td>
                    <td className="px-2 py-1.5 text-[11.5px] text-[var(--color-ink-2)]">{entry.target}</td>
                    <td className="px-2 py-1.5 text-[11.5px] text-[var(--color-ink-3)]">{entry.actor_label}</td>
                    <td className="px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">{dayTime(entry.ts)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-4 text-[12px] text-[var(--color-ink-3)]">No audit entries yet.</div>
          )}
        </Panel>
      ) : null}

      <Dialog
        open={keyDialog}
        onClose={() => setKeyDialog(false)}
        title="New API key"
        footer={
          <>
            <Button onClick={() => setKeyDialog(false)}>Cancel</Button>
            <Button variant="primary" onClick={() => createKey.mutate()} disabled={createKey.isPending}>
              Create
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2.5">
          <Field label="Name">
            <Input value={keyName} onChange={(event) => setKeyName(event.target.value)} />
          </Field>
          <Field label="Scopes" hint="read, write, ingest, admin">
            <Input value={keyScopes} onChange={(event) => setKeyScopes(event.target.value)} />
          </Field>
        </div>
      </Dialog>

      <Dialog open={Boolean(issued)} onClose={() => setIssued(null)} title="Copy this key now">
        <p className="mb-2 text-[12px] text-[var(--color-ink-2)]">It is stored hashed and cannot be shown again.</p>
        <div className="flex items-center gap-2 rounded-[5px] border border-[var(--color-line)] p-2">
          <code className="truncate font-mono text-[11.5px]">{issued}</code>
          <CopyButton value={issued ?? ""} />
        </div>
      </Dialog>
    </Screen>
  );
}
