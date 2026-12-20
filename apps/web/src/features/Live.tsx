/** Live tail: a real SSE stream, pausable, with a bounded buffer. */
import { useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import { Badge, Button, EmptyState, Panel, PanelHeader, StatusDot } from "../components/ui";
import { useLiveSpans } from "../lib/useLiveSpans";
import { ago, clock, ms, truncate, usd } from "../lib/format";

export function LivePage() {
  const [paused, setPaused] = useState(false);
  const live = useLiveSpans(200, !paused);

  return (
    <Screen>
      <CompactHeader
        title="Live tail"
        subtitle={
          paused
            ? "paused — the stream is closed, no events are buffered"
            : live.state === "open"
              ? "streaming spans as they are ingested"
              : "connecting to the event stream…"
        }
        actions={
          <>
            <span className="flex items-center gap-1.5 font-mono text-[10.5px] uppercase tracking-[0.1em] text-[var(--color-ink-3)]">
              <span className="live-dot" data-state={paused ? "closed" : live.state === "open" ? "open" : "connecting"} />
              {paused ? "paused" : live.state}
            </span>
            <Button onClick={() => setPaused((value) => !value)}>{paused ? "Resume" : "Pause"}</Button>
            <Button variant="ghost" onClick={live.clear}>
              Clear
            </Button>
          </>
        }
      />

      <Panel className="overflow-hidden">
        <PanelHeader title="Events" subtitle={`${live.spans.length} buffered`} />
        {live.spans.length === 0 ? (
          <EmptyState
            title={paused ? "Paused" : "Waiting for spans"}
            hint="Ingest something — or use Generate demo traces on the Overview screen."
          />
        ) : (
          <div className="max-h-[calc(100vh-190px)] overflow-auto">
            <table className="w-full">
              <thead className="sticky top-0 bg-[var(--color-surface-2)]">
                <tr className="label">
                  <th className="px-2 py-1 text-left">span</th>
                  <th className="px-2 py-1 text-left">kind</th>
                  <th className="px-2 py-1 text-left">model</th>
                  <th className="px-2 py-1 text-right">latency</th>
                  <th className="px-2 py-1 text-right">cost</th>
                  <th className="px-2 py-1 text-right">seen</th>
                  <th className="px-2 py-1 text-right">at</th>
                </tr>
              </thead>
              <tbody>
                {live.spans.map((span) => (
                  <tr key={`${span.span_id}-${span.start_time}`} className="border-t border-[var(--color-line)]">
                    <td className="flex items-center gap-1.5 px-2 py-1 font-mono text-[11.5px]">
                      <StatusDot status={span.status} />
                      <span className="truncate" title={span.name}>
                        {truncate(span.name, 60)}
                      </span>
                    </td>
                    <td className="px-2 py-1">
                      <Badge>{span.kind}</Badge>
                    </td>
                    <td className="px-2 py-1 text-[11.5px] text-[var(--color-ink-2)]">{span.model ?? "—"}</td>
                    <td className="num px-2 py-1 text-right text-[11.5px]">{ms(span.latency_ms)}</td>
                    <td className="num px-2 py-1 text-right text-[11.5px]">{usd(span.cost_usd)}</td>
                    <td className="num px-2 py-1 text-right text-[10.5px] text-[var(--color-ink-3)]">{ago(span.start_time)}</td>
                    <td className="num px-2 py-1 text-right text-[10.5px] text-[var(--color-ink-3)]">{clock(span.start_time)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </Screen>
  );
}
