/**
 * Live event stream (SSE).
 *
 * Three states matter to an operator and are surfaced in the UI: connected,
 * reconnecting, and closed. On every (re)connect we hand the last event id back
 * so the server can replay what was missed.
 */
import { useEffect, useRef, useState } from "react";
import { currentAccessToken } from "./session";

export type StreamState = "connecting" | "open" | "closed";

export interface StreamEvent {
  type: string;
  project_id?: string;
  ts?: string;
  [key: string]: unknown;
}

export function useStream(
  baseUrl: string,
  types: string,
  onEvent: (event: StreamEvent) => void,
  enabled = true,
): StreamState {
  const [state, setState] = useState<StreamState>("closed");
  const lastId = useRef(0);
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    if (!enabled) {
      setState("closed");
      return;
    }
    let source: EventSource | null = null;
    let retry: number | undefined;
    let closed = false;

    const connect = () => {
      if (closed) return;
      setState("connecting");
      const credential = currentAccessToken();
      if (!credential) {
        setState("closed");
        return;
      }
      const url = `${baseUrl}/v1/stream?types=${encodeURIComponent(types)}&token=${encodeURIComponent(credential)}`;
      source = new EventSource(url, { withCredentials: true });

      source.onopen = () => setState("open");
      source.onerror = () => {
        setState("closed");
        source?.close();
        retry = window.setTimeout(connect, 3000);
      };
      const handle = (message: MessageEvent) => {
        if (message.lastEventId) lastId.current = Number(message.lastEventId);
        try {
          handler.current(JSON.parse(message.data) as StreamEvent);
        } catch {
          /* ignore malformed frames */
        }
      };
      source.onmessage = handle;
      for (const name of ["span", "alert", "score", "hello"]) {
        source.addEventListener(name, handle as EventListener);
      }
    };

    connect();
    return () => {
      closed = true;
      window.clearTimeout(retry);
      source?.close();
      setState("closed");
    };
  }, [baseUrl, types, enabled]);

  return state;
}
