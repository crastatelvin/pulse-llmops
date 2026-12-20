/** Trace detail: waterfall, span inspector, payloads and scores. */
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "@tanstack/react-router";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  Collapse,
  CopyButton,
  EmptyState,
  ErrorState,
  JsonBlock,
  Panel,
  PanelHeader,
  Skeleton,
  StatusDot,
} from "../components/ui";
import { usePayload, useSpanScores, useTrace } from "../lib/queries";
import { KIND_COLOR, clock, duration, ms, num, truncate, usd } from "../lib/format";
import type { Span } from "../lib/api";

function depthOf(span: Span, byId: Map<string, Span>): number {
  let depth = 0;
  let current = span;
  while (current.parent_span_id && byId.has(current.parent_span_id) && depth < 12) {
    current = byId.get(current.parent_span_id)!;
    depth += 1;
  }
  return depth;
}

export function TraceDetailPage() {
  const { traceId } = useParams({ strict: false }) as { traceId: string };
  const navigate = useNavigate();
  const trace = useTrace(traceId);
  const [selected, setSelected] = useState<string | null>(null);

  const spans = trace.data?.spans ?? [];
  const byId = useMemo(() => new Map(spans.map((span) => [span.span_id, span])), [spans]);
  const start = useMemo(
    () => Math.min(...spans.map((span) => Date.parse(span.start_time)).filter((v) => !Number.isNaN(v))),
    [spans],
  );
  const total = useMemo(() => {
    if (!spans.length || Number.isNaN(start)) return 1;
    const end = Math.max(...spans.map((span) => Date.parse(span.end_time ?? span.start_time)));
    return Math.max(1, end - start);
  }, [spans, start]);

  const active = selected ? byId.get(selected) : spans[0];

  if (trace.isLoading) {
    return (
      <Screen>
        <Skeleton className="h-6 w-64" />
        <Skeleton className="mt-3 h-[420px] w-full" />
      </Screen>
    );
  }
  if (trace.isError) {
    return (
      <Screen>
        <ErrorState error={trace.error as Error} onRetry={() => trace.refetch()} />
      </Screen>
    );
  }
  if (!trace.data) return null;

  return (
    <Screen>
      <CompactHeader
        title={trace.data.trace.root_name}
        subtitle={`${traceId} · ${trace.data.trace.span_count} spans · ${usd(trace.data.trace.total_cost_usd)} · ${ms(trace.data.trace.max_latency_ms)} max`}
        actions={
          <>
            <CopyButton value={traceId} label="Copy trace id" />
            <Button onClick={() => navigate({ to: "/traces" as never, search: {} as never })}>
              Back to traces
            </Button>
          </>
        }
      />

      <div className="grid gap-2 lg:grid-cols-[1.15fr_1fr]">
        <Panel>
          <PanelHeader
            title="Waterfall"
            subtitle={`${duration(trace.data.trace.started_at, trace.data.trace.ended_at)}ms total`}
            actions={
              trace.data.trace.error_count ? <Badge tone="err">{trace.data.trace.error_count} errors</Badge> : <Badge tone="ok">clean</Badge>
            }
          />
          <div className="max-h-[calc(100vh-230px)] overflow-auto px-2 pb-2">
            <div className="mb-1 flex items-center gap-2 pr-16 pl-[190px]">
              {[0, 0.25, 0.5, 0.75, 1].map((fraction) => (
                <span
                  key={fraction}
                  className="font-mono text-[9.5px] text-[var(--color-ink-3)]"
                  style={{ flex: 1, textAlign: fraction === 0 ? "left" : fraction === 1 ? "right" : "center" }}
                >
                  {ms(Math.round(total * fraction))}
                </span>
              ))}
            </div>
            <div className="relative">
              {spans.map((span) => {
                const offset = Number.isNaN(start) ? 0 : Math.max(0, Date.parse(span.start_time) - start);
                const width = Math.max(2, ((span.latency_ms ?? 0) / total) * 100);
                const left = Math.min(96, (offset / total) * 100);
                const depth = depthOf(span, byId);
                const isActive = active?.span_id === span.span_id;
                return (
                  <button
                    key={span.span_id}
                    onClick={() => setSelected(span.span_id)}
                    className="group flex w-full items-center gap-2 rounded-[3px] px-1 py-[3px] text-left hover:bg-[var(--color-surface-2)]"
                    style={{ background: isActive ? "var(--color-signal-soft)" : undefined }}
                    aria-pressed={isActive}
                  >
                    <span className="flex min-w-0 items-center gap-1.5" style={{ width: 190, paddingLeft: depth * 10 }}>
                      <StatusDot status={span.status} />
                      <span className="truncate font-mono text-[11px]" title={span.name}>
                        {truncate(span.name, 26)}
                      </span>
                    </span>
                    <span className="relative h-[14px] flex-1 rounded-[2px] bg-[var(--color-surface-2)]">
                      <span
                        className="absolute top-[3px] h-[8px] rounded-[2px]"
                        style={{
                          left: `${left}%`,
                          width: `${width}%`,
                          background: span.status === "error" ? "var(--color-err)" : KIND_COLOR[span.kind] ?? "var(--color-data-2)",
                          opacity: 0.85,
                        }}
                      />
                    </span>
                    <span className="num w-[64px] text-right text-[10.5px] text-[var(--color-ink-3)]" title={`${Math.round(((span.latency_ms ?? 0) / total) * 100)}% of the trace`}>
                      {ms(span.latency_ms)}
                    </span>
                  </button>
                );
              })}
              {!spans.length ? <EmptyState title="No spans in this trace" /> : null}
            </div>
          </div>
        </Panel>

        <Panel className="min-w-0">
          <PanelHeader
            title={active ? active.name : "Span"}
            subtitle={active ? `${active.kind} · ${active.model ?? "no model"} · ${clock(active.start_time)}` : undefined}
            actions={active ? <Badge tone={active.status === "error" ? "err" : "ok"}>{active.status}</Badge> : null}
          />
          {active ? <SpanInspector span={active} /> : <EmptyState title="Select a span" />}
        </Panel>
      </div>
    </Screen>
  );
}

function SpanInspector({ span }: { span: Span }) {
  const payload = usePayload(span.span_id);
  const scores = useSpanScores(span.span_id);

  return (
    <div className="max-h-[calc(100vh-210px)] overflow-auto px-3 pb-3">
      <div className="grid grid-cols-2 gap-x-3 gap-y-1 py-1 text-[11.5px]">
        <span className="text-[var(--color-ink-3)]">latency</span>
        <span className="num text-right">{ms(span.latency_ms)}</span>
        <span className="text-[var(--color-ink-3)]">cost</span>
        <span className="num text-right">{usd(span.cost_usd)}</span>
        <span className="text-[var(--color-ink-3)]">tokens in / out</span>
        <span className="num text-right">
          {num(span.input_tokens)} / {num(span.output_tokens)}
        </span>
        <span className="text-[var(--color-ink-3)]">ttft</span>
        <span className="num text-right">{span.ttft_ms ? ms(span.ttft_ms) : "—"}</span>
        <span className="text-[var(--color-ink-3)]">session</span>
        <span className="truncate text-right font-mono text-[11px]">{span.session_id ?? "—"}</span>
        <span className="text-[var(--color-ink-3)]">user</span>
        <span className="truncate text-right font-mono text-[11px]">{span.user_id ?? "—"}</span>
        <span className="text-[var(--color-ink-3)]">environment</span>
        <span className="truncate text-right font-mono text-[11px]">{span.environment ?? "—"}</span>
        <span className="text-[var(--color-ink-3)]">span id</span>
        <span className="truncate text-right font-mono text-[11px]">{span.span_id}</span>
      </div>

      {span.error_message ? (
        <div className="mt-2 rounded-[5px] border border-[color-mix(in_oklab,var(--color-err)_35%,transparent)] bg-[color-mix(in_oklab,var(--color-err)_10%,transparent)] p-2 text-[11.5px] text-[var(--color-err)]">
          <div className="font-mono text-[10.5px] uppercase tracking-wider">{span.error_type ?? "error"}</div>
          {span.error_message}
        </div>
      ) : null}

      <div className="mt-2 divide-y divide-[var(--color-line)]">
        <Collapse title="Input" defaultOpen>
          {payload.isLoading ? <Skeleton className="h-16 w-full" /> : <JsonBlock value={payload.data?.input} />}
        </Collapse>
        <Collapse title="Output" defaultOpen>
          {payload.isLoading ? <Skeleton className="h-16 w-full" /> : <JsonBlock value={payload.data?.output} />}
        </Collapse>
        {payload.data?.tool_args ? (
          <Collapse title="Tool arguments">
            <JsonBlock value={payload.data.tool_args} />
          </Collapse>
        ) : null}
        {payload.data?.redacted ? (
          <div className="py-1.5">
            <Badge tone="warn">redacted</Badge>
            <span className="ml-1.5 text-[11px] text-[var(--color-ink-3)]">PII was removed before storage</span>
          </div>
        ) : null}
        <Collapse title={`Attributes (${Object.keys(span.attributes ?? {}).length})`}>
          <JsonBlock value={span.attributes} />
        </Collapse>
        <Collapse title={`Scores (${scores.data?.items?.length ?? 0})`}>
          {scores.data?.items?.length ? (
            <ul className="space-y-1">
              {scores.data.items.map((score) => (
                <li key={score.id} className="flex items-center gap-2 text-[11.5px]">
                  <Badge tone={score.value >= 0.5 ? "ok" : "err"}>{score.value.toFixed(2)}</Badge>
                  <span className="min-w-0 flex-1 truncate">{score.evaluator}</span>
                  <span className="font-mono text-[10px] text-[var(--color-ink-3)]">{score.source}</span>
                </li>
              ))}
            </ul>
          ) : (
            <div className="py-1 text-[11.5px] text-[var(--color-ink-3)]">No scores for this span yet</div>
          )}
        </Collapse>
      </div>
    </div>
  );
}
