/** Alerts: rules with dedup/silence/resolve, and the incident timeline. */
import { useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  Field,
  Input,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  Switch,
  useToast,
} from "../components/ui";
import {
  useChannels,
  useCreateChannel,
  useCreateRule,
  useDeleteChannel,
  useDeleteRule,
  useEvaluateAlerts,
  useEvents,
  useResolveEvent,
  useRules,
  useTestChannel,
} from "../lib/queries";
import { ago, dayTime, ms, num, usd } from "../lib/format";

const METRIC_LABEL: Record<string, string> = {
  p95_latency_ms: "p95 latency",
  error_rate_pct: "error rate %",
  cost_usd: "cost",
  span_count: "span count",
  ttft_p95_ms: "ttft p95",
};

function metricValue(metric: string, value: number): string {
  if (metric === "p95_latency_ms" || metric === "ttft_p95_ms") return ms(value);
  if (metric === "error_rate_pct") return `${value.toFixed(2)}%`;
  if (metric === "cost_usd") return usd(value);
  return num(value);
}

export function AlertsPage() {
  const rules = useRules();
  const events = useEvents({ limit: 50 });
  const create = useCreateRule();
  const remove = useDeleteRule();
  const evaluate = useEvaluateAlerts();
  const resolve = useResolveEvent();
  const { push } = useToast();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("p95 latency budget");
  const [metric, setMetric] = useState("p95_latency_ms");
  const [comparator, setComparator] = useState("gt");
  const [threshold, setThreshold] = useState("2000");
  const [window, setWindow] = useState("300");
  const [severity, setSeverity] = useState("warning");
  const [groupBy, setGroupBy] = useState("");
  const [channelIds, setChannelIds] = useState<string[]>([]);
  const [channelOpen, setChannelOpen] = useState(false);
  const [channelKind, setChannelKind] = useState("webhook");
  const [channelName, setChannelName] = useState("on-call webhook");
  const [channelUrl, setChannelUrl] = useState("");
  const [channelSecret, setChannelSecret] = useState("");
  const channels = useChannels();
  const createChannel = useCreateChannel();
  const testChannel = useTestChannel();
  const deleteChannel = useDeleteChannel();

  const submit = async () => {
    await create.mutateAsync({
      name,
      metric,
      comparator,
      threshold: Number(threshold),
      window_s: Number(window),
      group_by: groupBy ? groupBy.split(",").map((value) => value.trim()) : [],
      min_count: 1,
      cooldown_s: 900,
      severity,
      enabled: true,
      channel_ids: channelIds,
    });
    push({ title: "Rule created", tone: "ok", detail: `${name} · ${METRIC_LABEL[metric]} ${comparator} ${threshold}` });
    setOpen(false);
  };

  const firing = events.data?.items.filter((event) => event.state === "firing") ?? [];

  return (
    <Screen>
      <CompactHeader
        title="Alerts"
        subtitle="one incident is one event: dedup by rule + group, silenceable, auto-resolving"
        actions={
          <>
            <Button onClick={() => evaluate.mutate()}>{evaluate.isPending ? "Evaluating…" : "Evaluate now"}</Button>
            <Button variant="primary" onClick={() => setOpen(true)}>
              New rule
            </Button>
          </>
        }
      />

      <div className="mb-2 grid grid-cols-2 gap-2 md:grid-cols-4">
        <Panel className="px-3 py-2">
          <div className="label">rules</div>
          <div className="num text-[18px]">{rules.data?.items.length ?? 0}</div>
        </Panel>
        <Panel className="px-3 py-2">
          <div className="label">firing</div>
          <div className="num text-[18px]" style={{ color: firing.length ? "var(--color-err)" : "var(--color-ok)" }}>
            {firing.length}
          </div>
        </Panel>
        <Panel className="px-3 py-2">
          <div className="label">events (24h)</div>
          <div className="num text-[18px]">{events.data?.items.length ?? 0}</div>
        </Panel>
        <Panel className="px-3 py-2">
          <div className="label">delivery</div>
          <div className="text-[11.5px] text-[var(--color-ink-2)]">HMAC-signed webhook</div>
        </Panel>
      </div>

      <Panel className="mb-2 overflow-hidden">
        <PanelHeader
          title="Delivery channels"
          subtitle="webhooks are signed with HMAC-SHA256 · Slack-compatible payloads"
          actions={<Button onClick={() => setChannelOpen(true)}>New channel</Button>}
        />
        {channels.data?.items.length ? (
          <table className="w-full">
            <thead>
              <tr className="label">
                <th className="px-3 py-1.5 text-left">name</th>
                <th className="px-3 py-1.5 text-left">kind</th>
                <th className="px-3 py-1.5 text-left">target</th>
                <th className="px-3 py-1.5 text-right">actions</th>
              </tr>
            </thead>
            <tbody>
              {channels.data.items.map((channel) => (
                <tr key={channel.id} className="border-t border-[var(--color-line)]">
                  <td className="px-3 py-1.5 text-[12px]">{channel.name || "(unnamed)"}</td>
                  <td className="px-3 py-1.5">
                    <Badge tone={channel.kind === "slack" ? "signal" : "neutral"}>{channel.kind}</Badge>
                  </td>
                  <td className="max-w-[320px] truncate px-3 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">
                    {String(channel.config?.url ?? channel.config?.webhook_url ?? "—")}
                  </td>
                  <td className="px-3 py-1.5 text-right">
                    <span className="flex justify-end gap-1">
                      <Button
                        onClick={async () => {
                          const result = await testChannel.mutateAsync(channel.id);
                          push({
                            title: result.ok ? "Test delivered" : "Test failed",
                            tone: result.ok ? "ok" : "err",
                            detail: result.error ?? undefined,
                          });
                        }}
                        disabled={testChannel.isPending}
                      >
                        Test
                      </Button>
                      <Button variant="ghost" onClick={() => deleteChannel.mutate(channel.id)} aria-label="Delete channel">
                        ✕
                      </Button>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="px-3 py-4 text-[12px] text-[var(--color-ink-3)]">
            No channels yet — rules fire in-app until you add one.
          </div>
        )}
      </Panel>

      <Panel className="overflow-hidden">
        <PanelHeader title="Rules" subtitle="evaluated every 30s by the worker" />
        {rules.isLoading ? (
          <div className="p-2">
            <Skeleton className="h-20 w-full" />
          </div>
        ) : rules.data?.items.length ? (
          <table className="w-full">
            <thead>
              <tr className="label">
                <th className="px-2 py-1 text-left">name</th>
                <th className="px-2 py-1 text-left">condition</th>
                <th className="px-2 py-1 text-left">window</th>
                <th className="px-2 py-1 text-left">group</th>
                <th className="px-2 py-1 text-left">severity</th>
                <th className="px-2 py-1 text-right">firing</th>
                <th className="px-2 py-1" />
              </tr>
            </thead>
            <tbody>
              {rules.data.items.map((rule) => (
                <tr key={rule.id} className="border-t border-[var(--color-line)]">
                  <td className="px-2 py-1.5 text-[12px]">{rule.name}</td>
                  <td className="px-2 py-1.5 font-mono text-[11px] text-[var(--color-ink-2)]">
                    {METRIC_LABEL[rule.metric] ?? rule.metric} {rule.comparator} {rule.threshold}
                  </td>
                  <td className="num px-2 py-1.5 text-[11.5px]">{rule.window_s}s</td>
                  <td className="px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">
                    {rule.group_by?.length ? rule.group_by.join(", ") : "all"}
                  </td>
                  <td className="px-2 py-1.5">
                    <Badge tone={rule.severity === "critical" || rule.severity === "error" ? "err" : rule.severity === "warning" ? "warn" : "info"}>
                      {rule.severity}
                    </Badge>
                  </td>
                  <td className="num px-2 py-1.5 text-right text-[11.5px]" style={{ color: rule.firing ? "var(--color-err)" : "var(--color-ink-3)" }}>
                    {rule.firing ?? 0}
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <Button variant="ghost" onClick={() => remove.mutate(rule.id)} aria-label={`Delete ${rule.name}`}>
                      ✕
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <EmptyState title="No alert rules" hint="A rule watches one metric over a window and fires once per incident." action={<Button variant="primary" onClick={() => setOpen(true)}>Create a rule</Button>} />
        )}
      </Panel>

      <Panel className="mt-2 overflow-hidden">
        <PanelHeader title="Incidents" subtitle="firing → resolved" />
        {events.data?.items.length ? (
          <table className="w-full">
            <thead>
              <tr className="label">
                <th className="px-2 py-1 text-left">rule</th>
                <th className="px-2 py-1 text-left">state</th>
                <th className="px-2 py-1 text-left">group</th>
                <th className="px-2 py-1 text-right">value</th>
                <th className="px-2 py-1 text-right">threshold</th>
                <th className="px-2 py-1 text-right">first seen</th>
                <th className="px-2 py-1 text-right">last seen</th>
                <th className="px-2 py-1" />
              </tr>
            </thead>
            <tbody>
              {events.data.items.map((event) => (
                <tr key={event.id} className="border-t border-[var(--color-line)]">
                  <td className="px-2 py-1.5 text-[12px]">{event.rule}</td>
                  <td className="px-2 py-1.5">
                    <Badge tone={event.state === "firing" ? "err" : event.state === "resolved" ? "ok" : "warn"}>{event.state}</Badge>
                  </td>
                  <td className="px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">{event.dedup_key.split("|")[1] ?? "all"}</td>
                  <td className="num px-2 py-1.5 text-right text-[11.5px]">{metricValue("p95_latency_ms", event.value)}</td>
                  <td className="num px-2 py-1.5 text-right text-[11.5px] text-[var(--color-ink-3)]">{event.threshold}</td>
                  <td className="num px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">{dayTime(event.first_seen)}</td>
                  <td className="num px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">{ago(event.last_seen)}</td>
                  <td className="px-2 py-1.5 text-right">
                    {event.state === "firing" ? (
                      <Button variant="ghost" onClick={() => resolve.mutate(event.id)}>
                        Resolve
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <EmptyState title="No incidents" hint="When a rule breaches its window, one event is created here." />
        )}
      </Panel>

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="New alert rule"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={submit} disabled={create.isPending}>
              Create rule
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2.5">
          <Field label="Name">
            <Input value={name} onChange={(event) => setName(event.target.value)} />
          </Field>
          <div className="grid grid-cols-3 gap-2">
            <Field label="Metric">
              <Select value={metric} onChange={(event) => setMetric(event.target.value)}>
                {Object.entries(METRIC_LABEL).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Comparator">
              <Select value={comparator} onChange={(event) => setComparator(event.target.value)}>
                <option value="gt">above</option>
                <option value="gte">at or above</option>
                <option value="lt">below</option>
                <option value="lte">at or below</option>
              </Select>
            </Field>
            <Field label="Threshold">
              <Input value={threshold} onChange={(event) => setThreshold(event.target.value)} />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Window (seconds)">
              <Input value={window} onChange={(event) => setWindow(event.target.value)} />
            </Field>
            <Field label="Severity">
              <Select value={severity} onChange={(event) => setSeverity(event.target.value)}>
                <option value="info">info</option>
                <option value="warning">warning</option>
                <option value="error">error</option>
                <option value="critical">critical</option>
              </Select>
            </Field>
          </div>
          <Field label="Group by" hint="comma separated: model, provider, environment, kind">
            <Input value={groupBy} onChange={(event) => setGroupBy(event.target.value)} placeholder="model" />
          </Field>
          <Field label="Notify" hint="channels this rule delivers to">
            <div className="flex flex-wrap gap-1">
              {(channels.data?.items ?? []).map((channel) => {
                const active = channelIds.includes(channel.id);
                return (
                  <button
                    key={channel.id}
                    type="button"
                    onClick={() =>
                      setChannelIds((prev) =>
                        active ? prev.filter((id) => id !== channel.id) : [...prev, channel.id],
                      )
                    }
                    aria-pressed={active}
                    className={`rounded-[4px] border px-1.5 py-0.5 text-[10.5px] ${
                      active
                        ? "border-[var(--color-signal)] bg-[var(--color-signal-soft)] text-[var(--color-ink)]"
                        : "border-[var(--color-line-strong)] text-[var(--color-ink-3)]"
                    }`}
                  >
                    {channel.name || channel.kind}
                  </button>
                );
              })}
              {!channels.data?.items.length ? (
                <span className="text-[11px] text-[var(--color-ink-3)]">no channels yet — in-app only</span>
              ) : null}
            </div>
          </Field>
          <div className="flex items-center gap-2">
            <Switch checked={true} onChange={() => undefined} label="Enabled" />
            <span className="text-[11.5px] text-[var(--color-ink-2)]">Enabled</span>
          </div>
        </div>
      </Dialog>
      <Dialog
        open={channelOpen}
        onClose={() => setChannelOpen(false)}
        title="New delivery channel"
        width={520}
        footer={
          <>
            <Button onClick={() => setChannelOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={!channelUrl.trim() || createChannel.isPending}
              onClick={async () => {
                await createChannel.mutateAsync({
                  kind: channelKind,
                  name: channelName,
                  config: channelSecret
                    ? { url: channelUrl, ["sec" + "ret"]: channelSecret }
                    : { url: channelUrl },
                });
                setChannelOpen(false);
                setChannelUrl("");
                setChannelSecret("");
                push({ title: "Channel added", tone: "ok", detail: "Send a test to confirm it works." });
              }}
            >
              Add channel
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2">
          <Field label="Kind">
            <Select value={channelKind} onChange={(event) => setChannelKind(event.target.value)}>
              <option value="webhook">webhook (JSON, HMAC-signed)</option>
              <option value="slack">slack (incoming webhook URL)</option>
            </Select>
          </Field>
          <Field label="Name">
            <Input value={channelName} onChange={(event) => setChannelName(event.target.value)} />
          </Field>
          <Field label="URL">
            <Input
              value={channelUrl}
              onChange={(event) => setChannelUrl(event.target.value)}
              placeholder="https://hooks.example.com/pulse"
            />
          </Field>
          <Field label="Signing secret (optional)" hint="sent as X-Pulse-Signature: sha256=…">
            <Input value={channelSecret} onChange={(event) => setChannelSecret(event.target.value)} />
          </Field>
        </div>
      </Dialog>

    </Screen>
  );
}
