/** Live span buffer fed by the SSE stream. */
import { useCallback, useRef, useState } from "react";
import { useStream, type StreamEvent, type StreamState } from "./useStream";

export interface LiveSpan {
  span_id: string;
  trace_id: string;
  name: string;
  kind: string;
  status: string;
  model: string | null;
  latency_ms: number | null;
  cost_usd: number;
  start_time: string;
}

export function useLiveSpans(limit = 50, enabled = true): { spans: LiveSpan[]; state: StreamState; clear: () => void } {
  const [spans, setSpans] = useState<LiveSpan[]>([]);
  const seen = useRef(new Set<string>());

  const onEvent = useCallback(
    (event: StreamEvent) => {
      if (event.type !== "span") return;
      const span = event as unknown as LiveSpan;
      const identity = `${span.span_id}:${span.start_time}`;
      if (seen.current.has(identity)) return;
      seen.current.add(identity);
      setSpans((prev) => [span, ...prev].slice(0, limit));
    },
    [limit],
  );

  const state = useStream(
    (import.meta.env.VITE_API_URL as string | undefined) ?? "/api",
    "span,alert",
    onEvent,
    enabled,
  );

  return { spans, state, clear: () => setSpans([]) };
}
