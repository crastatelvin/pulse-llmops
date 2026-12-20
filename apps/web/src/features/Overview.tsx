/** Overview: the one screen an on-call engineer opens first. */
import { useState } from "react";
import { Link, useSearch } from "@tanstack/react-router";
import { CompactHeader, Screen } from "../components/Screen";
import { Kpi, Badge, Button, EmptyState, ErrorState, Panel, PanelHeader, Skeleton, StatusDot } from "../components/ui";
import { ShareBar, Sparkline, TimeSeries } from "../components/charts";
import { useBreakdown, usePareto, useSummary, useTimeseries } from "../lib/queries";
import { useRange } from "../components/Shell";
import { ago, clock, compact, dayTime, ms, num, pct, truncate, usd } from "../lib/format";
import { useLiveSpans } from "../lib/useLiveSpans";

const COLORS = {
  p95: "var(--color-data-2)",
  error: "var(--color-err)",
  cost: "var(--color-data-4)",
  tokens: "var(--color-data-1)",
  ttft: "var(--color-data-3)",
  count: "var(--color-data-5)",
};

export function OverviewPage() {
  const search = useSearch({ strict: false }) as { range?: string };
  const range = useRange(search?.range);
  const filters = { from: range.from, to: range.to };
  const summary = useSummary(filters);
  const previous = useSummary({
    from: new Date(Date.parse(range.from) - (Date.parse(range.to) - Date.parse(range.from))).toISOString(),
    to: range.from,
  });
  const dense = (summary.data?.span_count ?? 0) >= 500;
  const interval =
    range.id === "15m"
      ? "1m"
      : range.id === "1h"
        ? "5m"
        : range.id === "6h"
          ? "15m"
          : dense
            ? "1h"
            : "5m";
  const series = useTimeseries({ ...filters, interval });
  const pareto = usePareto(filters);
  const models = useBreakdown({ ...filters, by: "model" });
  const live = useLiveSpans(8);
  const [chart, setChart] = useState<"latency" | "throughput" | "cost" | "tokens">("latency");

  const points = series.data?.points ?? [];
  const spark = (key: keyof (typeof points)[number]) => points.map((point) => Number(point[key] ?? 0));
  const delta = (current?: number, before?: number, invert = false) => {
    if (!current || !before) return undefined;
    const change = ((current - before) / before) * 100;
    const rising = change >= 0;
    const good = invert ? !rising : rising;
    return `${rising ? "▲" : "▼"} ${Math.abs(change).toFixed(1)}% vs prev · ${good ? "better" : "worse"}`;
  };
  const empty = (summary.data?.span_count ?? 0) === 0 && !summary.isLoading;

  return (
    <Screen>
      <CompactHeader
        title="Overview"
        subtitle={`${range.label} window · ${summary.data ? `${num(summary.data.span_count)} spans` : "loading"}`}
        actions={
          <>
            {summary.data?.window ? (
              <span className="hidden font-mono text-[10.5px] text-[var(--color-ink-3)] lg:inline">
                {dayTime(summary.data.window.from)} → {clock(summary.data.window.to)}
              </span>
            ) : null}
            {summary.data?.span_count ? null : (
              <Link to={"/settings" as never} className="text-[11.5px] text-[var(--color-signal)]">
                Send your first trace →
              </Link>
            )}
          </>
        }
      />

      {summary.isError ? <ErrorState error={summary.error as Error} onRetry={() => summary.refetch()} /> : null}

      {empty ? (
        <EmptyState
          title="No telemetry yet"
          hint={
            <>
              PULSE shows only telemetry it actually received. Instrument your app with the SDK or send
              spans to <span className="font-mono">POST /v1/traces</span> (OTLP) — the working snippet is in
              Settings.
            </>
          }
          action={
            <Link to={"/settings" as never}>
              <Button variant="primary" size="md">
                Open the quickstart
              </Button>
            </Link>
          }
        />
      ) : null}

      <div className="panel mt-2 grid grid-cols-2 divide-x divide-[var(--color-line)] md:grid-cols-3 lg:grid-cols-6">
        {summary.isLoading
          ? Array.from({ length: 6 }).map((_, index) => (
              <div key={index} className="px-3 py-2.5">
                <Skeleton className="h-2.5 w-16" />
                <Skeleton className="mt-2 h-5 w-20" />
              </div>
            ))
          : null}
        {summary.data ? (
          <>
            <Kpi
              label="spans"
              value={compact(summary.data.span_count)}
              delta={delta(summary.data.span_count, previous.data?.span_count) ?? `${compact(summary.data.trace_count)} traces · ${compact(summary.data.session_count)} sessions`}
              spark={<Sparkline values={spark("span_count")} color="var(--color-data-5)" />}
            />
            <Kpi
              label="p95 latency"
              value={ms(summary.data.p95_ms)}
              delta={delta(summary.data.p95_ms, previous.data?.p95_ms, true) ?? `p50 ${ms(summary.data.p50_ms)} · p99 ${ms(summary.data.p99_ms)}`}
              spark={<Sparkline values={spark("p95_ms")} color="var(--color-data-2)" />}
            />
            <Kpi
              label="error rate"
              value={pct(summary.data.error_rate_pct)}
              tone={summary.data.error_rate_pct > 5 ? "err" : summary.data.error_rate_pct > 1 ? "warn" : "ok"}
              delta={delta(summary.data.error_rate_pct, previous.data?.error_rate_pct, true) ?? `${num(summary.data.error_count)} failed spans`}
              spark={<Sparkline values={spark("error_rate_pct")} color="var(--color-err)" />}
            />
            <Kpi
              label="cost"
              value={usd(summary.data.cost_usd)}
              delta={delta(summary.data.cost_usd, previous.data?.cost_usd, true) ?? `${usd(summary.data.cost_usd / Math.max(1, summary.data.span_count))} per span`}
              spark={<Sparkline values={spark("cost_usd")} color="var(--color-data-4)" />}
            />
            <Kpi
              label="ttft p95"
              value={summary.data.ttft_p95_ms ? ms(summary.data.ttft_p95_ms) : "—"}
              delta={delta(summary.data.ttft_p95_ms ?? 0, previous.data?.ttft_p95_ms ?? 0, true) ?? "time to first token"}
              spark={<Sparkline values={spark("ttft_p95_ms")} color="var(--color-data-3)" />}
            />
            <Kpi
              label="tokens"
              value={compact((summary.data.input_tokens ?? 0) + (summary.data.output_tokens ?? 0))}
              hint={`${compact(summary.data.input_tokens)} in / ${compact(summary.data.output_tokens)} out`}
              spark={<Sparkline values={spark("tokens")} color="var(--color-data-1)" />}
            />
          </>
        ) : null}
      </div>

      <Panel className="mt-2">
        <PanelHeader
          title="Trend"
          subtitle={series.data ? `${series.data.interval} buckets · ${series.data.step_seconds}s step` : "loading"}
          actions={
            <div className="flex items-center gap-0.5 rounded-[5px] border border-[var(--color-line)] p-0.5">
              {(["latency", "throughput", "cost", "tokens"] as const).map((option) => (
                <button
                  key={option}
                  onClick={() => setChart(option)}
                  aria-pressed={chart === option}
                  className={`rounded-[3px] px-1.5 py-[3px] text-[11px] capitalize ${
                    chart === option
                      ? "bg-[var(--color-surface-3)] text-[var(--color-ink)]"
                      : "text-[var(--color-ink-3)]"
                  }`}
                >
                  {option}
                </button>
              ))}
            </div>
          }
        />
        <div className="px-2 pb-2">
          {series.isLoading ? <Skeleton className="h-[168px] w-full" /> : null}
          {points.length ? (
            chart === "latency" ? (
              <TimeSeries
                data={points as unknown as Array<Record<string, number>>}
                xKey="bucket"
                height={168}
                yFormat={(value) => ms(value)}
                series={[
                  { key: "p95_ms", label: "p95", color: COLORS.p95, fill: true },
                  { key: "avg_latency_ms", label: "avg", color: COLORS.ttft },
                ]}
              />
            ) : chart === "throughput" ? (
              <TimeSeries
                data={points as unknown as Array<Record<string, number>>}
                xKey="bucket"
                height={168}
                yFormat={(value) => compact(value)}
                series={[
                  { key: "span_count", label: "spans", color: COLORS.count, fill: true },
                  { key: "error_count", label: "errors", color: COLORS.error },
                ]}
              />
            ) : chart === "cost" ? (
              <TimeSeries
                data={points as unknown as Array<Record<string, number>>}
                xKey="bucket"
                height={168}
                yFormat={(value) => usd(value)}
                series={[{ key: "cost_usd", label: "cost", color: COLORS.cost, fill: true }]}
              />
            ) : (
              <TimeSeries
                data={points as unknown as Array<Record<string, number>>}
                xKey="bucket"
                height={168}
                yFormat={(value) => compact(value)}
                series={[{ key: "tokens", label: "tokens", color: COLORS.tokens, fill: true }]}
              />
            )
          ) : null}
        </div>
      </Panel>

      <div className="mt-2 grid gap-2 lg:grid-cols-2">
        <Panel>
          <PanelHeader title="Cost by model" subtitle="7 days · share of spend" />
          <div className="px-3 pb-3">
            {pareto.data?.items?.length ? (
              <table className="w-full">
                <thead>
                  <tr className="label">
                    <th className="pb-1 text-left">model</th>
                    <th className="pb-1 text-right">cost</th>
                    <th className="pb-1 text-right">share</th>
                    <th className="w-[90px] pb-1" />
                  </tr>
                </thead>
                <tbody>
                  {pareto.data.items.slice(0, 6).map((row) => (
                    <tr key={row.key} className="border-t border-[var(--color-line)]">
                      <td className="py-1.5 pr-2 text-[12px]">{truncate(row.key, 28)}</td>
                      <td className="py-1.5 text-right text-[12px]">{usd(row.cost_usd)}</td>
                      <td className="py-1.5 text-right text-[11px] text-[var(--color-ink-2)]">{pct(row.share_pct, 1)}</td>
                      <td className="py-1.5 pl-2">
                        <ShareBar value={row.share_pct ?? 0} color="var(--color-data-4)" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="py-6 text-center text-[12px] text-[var(--color-ink-3)]">No cost recorded yet</div>
            )}
          </div>
        </Panel>

        <Panel>
          <PanelHeader title="Models" subtitle="calls · p95 · error rate" />
          <div className="px-3 pb-3">
            {models.data?.items?.length ? (
              <table className="w-full">
                <thead>
                  <tr className="label">
                    <th className="pb-1 text-left">model</th>
                    <th className="pb-1 text-right">calls</th>
                    <th className="pb-1 text-right">p95</th>
                    <th className="pb-1 text-right">errors</th>
                  </tr>
                </thead>
                <tbody>
                  {models.data.items.slice(0, 6).map((row) => (
                    <tr key={row.key} className="border-t border-[var(--color-line)]">
                      <td className="py-1.5 pr-2 text-[12px]">{truncate(row.key, 30)}</td>
                      <td className="py-1.5 text-right text-[12px]">{num(row.span_count)}</td>
                      <td className="py-1.5 text-right text-[12px]">{ms(row.p95_ms)}</td>
                      <td className="py-1.5 text-right text-[12px]" style={{ color: row.error_count ? "var(--color-err)" : "var(--color-ink-3)" }}>
                        {num(row.error_count)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="py-6 text-center text-[12px] text-[var(--color-ink-3)]">No models observed yet</div>
            )}
          </div>
        </Panel>
      </div>

      <div className="mt-2 grid gap-2 lg:grid-cols-2">
        <Panel>
          <PanelHeader
            title="Recent errors"
            subtitle="last 5 failing spans"
            actions={<Link to={"/traces" as never} search={{ status: "error" } as never} className="text-[11.5px] text-[var(--color-signal)]">open in explorer</Link>}
          />
          <div className="px-3 pb-3">
            {summary.data?.errors?.length ? (
              <ul className="divide-y divide-[var(--color-line)]">
                {summary.data.errors.map((span) => (
                  <li key={span.span_id} className="flex items-center gap-2 py-1.5">
                    <StatusDot status="error" />
                    <span className="min-w-0 flex-1 truncate text-[12px]">{span.name}</span>
                    <Badge tone="err">{span.error_type ?? "error"}</Badge>
                    <span className="font-mono text-[10.5px] text-[var(--color-ink-3)]">{ago(span.start_time)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="py-6 text-center text-[12px] text-[var(--color-ink-3)]">No failing spans in this window</div>
            )}
          </div>
        </Panel>

        <Panel>
          <PanelHeader
            title="Live tail"
            subtitle="streaming from the server"
            actions={<span className="live-dot" data-state={live.state === "open" ? "open" : "closed"} />}
          />
          <div className="px-3 pb-3">
            {live.spans.length ? (
              <ul className="divide-y divide-[var(--color-line)]">
                {live.spans.map((span) => (
                  <li key={`${span.span_id}-${span.start_time}`} className="flex items-center gap-2 py-1.5">
                    <StatusDot status={span.status} />
                    <span className="min-w-0 flex-1 truncate font-mono text-[11.5px]">{span.name}</span>
                    <span className="font-mono text-[10.5px] text-[var(--color-ink-3)]">{ms(span.latency_ms)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="py-6 text-center text-[12px] text-[var(--color-ink-3)]">
                {live.state === "open" ? "Waiting for new spans…" : "Stream not connected"}
              </div>
            )}
          </div>
        </Panel>
      </div>
    </Screen>
  );
}
