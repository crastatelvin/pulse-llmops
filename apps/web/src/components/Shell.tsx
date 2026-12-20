/** App shell: rail, top bar, time range, live indicator, command palette. */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import { api, setAccessToken } from "../lib/api";
import { useStore, applyPrefs } from "../lib/store";
import { useStream, type StreamState } from "../lib/useStream";
import { Badge, Button, Dialog, Kbd, cn } from "./ui";

const NAV = [
  { to: "/", label: "Overview", key: "o" },
  { to: "/traces", label: "Traces", key: "t" },
  { to: "/live", label: "Live tail", key: "v" },
  { to: "/playground", label: "Playground", key: "p" },
  { to: "/evaluations", label: "Evaluations", key: "e" },
  { to: "/prompts", label: "Prompts", key: "m" },
  { to: "/datasets", label: "Datasets", key: "d" },
  { to: "/providers", label: "Providers", key: "r" },
  { to: "/alerts", label: "Alerts", key: "a" },
  { to: "/settings", label: "Settings", key: "s" },
] as const;

const RANGES = [
  { id: "15m", label: "15m", seconds: 900 },
  { id: "1h", label: "1h", seconds: 3600 },
  { id: "6h", label: "6h", seconds: 21600 },
  { id: "24h", label: "24h", seconds: 86400 },
  { id: "7d", label: "7d", seconds: 604800 },
] as const;

export type RangeId = (typeof RANGES)[number]["id"];

export function useRange(searchRange?: string): { id: RangeId; from: string; to: string; label: string } {
  const id = (RANGES.find((r) => r.id === searchRange)?.id ?? "24h") as RangeId;
  const range = RANGES.find((r) => r.id === id)!;
  const to = useMemo(() => new Date(), [id]);
  const from = useMemo(() => new Date(Date.now() - range.seconds * 1000), [id]);
  return { id, from: from.toISOString(), to: to.toISOString(), label: range.label };
}

function LivePill({ state }: { state: StreamState }) {
  const label = state === "open" ? "LIVE" : state === "connecting" ? "CONNECTING" : "OFFLINE";
  return (
    <span
      className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.1em]"
      style={{ color: state === "open" ? "var(--color-ok)" : state === "connecting" ? "var(--color-warn)" : "var(--color-err)" }}
      title={state === "open" ? "Receiving live events" : "Stream is not connected; data may be stale"}
    >
      <span className="live-dot" data-state={state} />
      {label}
    </span>
  );
}

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Array<{ id: string; label: string; hint?: string; run: () => void }>>([]);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    const base = [
      ...NAV.map((item) => ({
        id: item.to,
        label: `Go to ${item.label}`,
        hint: `g ${item.key}`,
        run: () => navigate({ to: item.to as never }),
      })),
      {
        id: "theme",
        label: "Toggle theme",
        hint: "dark / light",
        run: () => {
          const state = useStore.getState();
          const next = state.theme === "dark" ? "light" : "dark";
          state.setTheme(next);
          applyPrefs({ ...state, theme: next });
        },
      },
      {
        id: "density",
        label: "Toggle row density",
        hint: "compact / comfortable",
        run: () => {
          const state = useStore.getState();
          const next = state.density === "compact" ? "comfortable" : "compact";
          state.setDensity(next);
          applyPrefs({ ...state, density: next });
        },
      },
    ];
    setItems(base);
  }, [open, navigate]);

  const filtered = items.filter((item) => item.label.toLowerCase().includes(query.toLowerCase()));

  return (
    <Dialog open={open} onClose={onClose} title="Command palette" width={560}>
      <input
        autoFocus
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Type a command or screen…"
        aria-label="Command search"
        className="mb-2 w-full rounded-[5px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] px-2.5 py-2 text-[12.5px] outline-none focus:border-[var(--color-signal)]"
      />
      <ul className="divide-y divide-[var(--color-line)]">
        {filtered.map((item) => (
          <li key={item.id}>
            <button
              className="flex w-full items-center justify-between gap-3 px-1.5 py-2 text-left hover:bg-[var(--color-surface-2)]"
              onClick={() => {
                item.run();
                onClose();
              }}
            >
              <span className="text-[12.5px]">{item.label}</span>
              {item.hint ? <span className="font-mono text-[10px] text-[var(--color-ink-3)]">{item.hint}</span> : null}
            </button>
          </li>
        ))}
        {filtered.length === 0 ? (
          <li className="px-1.5 py-3 text-[12px] text-[var(--color-ink-3)]">No matches</li>
        ) : null}
      </ul>
    </Dialog>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { session, density, theme, setDensity, setTheme, commandOpen, setCommandOpen, setSession } = useStore();
  const location = useRouterState({ select: (state) => state.location });
  const navigate = useNavigate();
  const [provider, setProvider] = useState<{ active: string | null; configured: boolean; reason: string } | null>(null);
  const gPressed = useRef(false);

  const streamState = useStream(
    (import.meta.env.VITE_API_URL as string | undefined) ?? "/api",
    "span,alert",
    () => undefined,
    Boolean(session),
  );

  useEffect(() => {
    api.version().then((info) => setProvider(info.provider)).catch(() => setProvider(null));
  }, []);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName ?? "") || target?.isContentEditable;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandOpen(true);
        return;
      }
      if (typing) return;
      if (event.key === "?") {
        event.preventDefault();
        setCommandOpen(true);
        return;
      }
      if (event.key === "g") {
        gPressed.current = true;
        window.setTimeout(() => (gPressed.current = false), 800);
        return;
      }
      if (gPressed.current) {
        const match = NAV.find((item) => item.key === event.key.toLowerCase());
        if (match) {
          event.preventDefault();
          navigate({ to: match.to as never });
        }
        gPressed.current = false;
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [navigate, setCommandOpen]);

  const range = new URLSearchParams(location.searchStr).get("range") ?? "24h";
  const setRange = (id: string) => {
    const params = new URLSearchParams(location.searchStr);
    params.set("range", id);
    navigate({ to: location.pathname as never, search: Object.fromEntries(params) as never });
  };

  const signOut = () => {
    setAccessToken(null);
    setSession(null);
    navigate({ to: "/login" as never });
  };

  return (
    <div className="flex min-h-screen bg-[var(--color-surface-0)]">
      <aside className="sticky top-0 hidden h-screen shrink-0 flex-col border-r border-[var(--color-line)] bg-[var(--color-surface-1)] md:flex" style={{ width: "var(--rail-w)" }}>
        <div className="flex h-[46px] items-center gap-2 border-b border-[var(--color-line)] px-3">
          <svg viewBox="0 0 32 32" width="18" height="18" aria-hidden="true">
            <path d="M4 20h5l3-11 4 17 3-9h9" stroke="var(--color-signal)" strokeWidth="2.4" fill="none" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-[13px] font-semibold tracking-tight">PULSE</span>
          <span className="ml-auto font-mono text-[9.5px] text-[var(--color-ink-3)]">v2</span>
        </div>

        <nav className="flex-1 overflow-y-auto p-1.5" aria-label="Primary">
          {NAV.map((item) => {
            const active =
              item.to === "/" ? location.pathname === "/" : location.pathname.startsWith(item.to);
            return (
              <Link
                key={item.to}
                to={item.to as never}
                className={cn(
                  "mb-0.5 flex items-center justify-between rounded-[5px] px-2 py-[7px] text-[12.5px] transition-colors",
                  active
                    ? "bg-[var(--color-signal-soft)] text-[var(--color-ink)] shadow-[inset_2px_0_0_var(--color-signal)]"
                    : "text-[var(--color-ink-2)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-ink)]",
                )}
              >
                {item.label}
                <span className="ml-2 hidden shrink-0 whitespace-nowrap font-mono text-[9.5px] text-[var(--color-ink-3)] lg:inline">
                  g {item.key}
                </span>
              </Link>
            );
          })}
        </nav>

        <div className="border-t border-[var(--color-line)] p-2">
          {provider ? (
            <div className="mb-2 rounded-[5px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-2">
              <div className="label mb-1">model provider</div>
              <Badge tone={provider.configured ? "ok" : "warn"}>
                {provider.configured ? provider.active : "not connected"}
              </Badge>
              <div className="mt-1 text-[10.5px] leading-snug text-[var(--color-ink-3)]">
                {provider.configured ? "live credentials" : (
                  <>
                    no model provider —{" "}
                    <Link to={"/providers" as never} className="text-[var(--color-signal)]">
                      connect one
                    </Link>
                  </>
                )}
              </div>
            </div>
          ) : null}
          <div className="flex items-center gap-1.5">
            <Button variant="ghost" onClick={() => { const next = theme === "dark" ? "light" : "dark"; setTheme(next); applyPrefs({ density, theme: next }); }} title="Toggle theme">
              {theme === "dark" ? "☾" : "☀"}
            </Button>
            <Button variant="ghost" onClick={() => { const next = density === "compact" ? "comfortable" : "compact"; setDensity(next); applyPrefs({ density: next, theme }); }} title="Toggle density">
              {density === "compact" ? "⋮" : "⋯"}
            </Button>
            <div className="ml-auto truncate font-mono text-[10px] text-[var(--color-ink-3)]" title={session?.email}>
              {session?.email?.split("@")[0] ?? "—"}
            </div>
            <Button variant="ghost" onClick={signOut} title="Sign out">
              ⎋
            </Button>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-[46px] items-center gap-3 border-b border-[var(--color-line)] bg-[color-mix(in_oklab,var(--color-surface-0)_88%,transparent)] px-3 backdrop-blur">
          <div className="flex items-center gap-2 md:hidden">
            <span className="text-[13px] font-semibold">PULSE</span>
          </div>
          <div className="hidden items-center gap-1 rounded-[5px] border border-[var(--color-line)] p-0.5 md:flex">
            {RANGES.map((option) => (
              <button
                key={option.id}
                onClick={() => setRange(option.id)}
                aria-pressed={range === option.id}
                className={cn(
                  "rounded-[3px] px-1.5 py-[3px] font-mono text-[10.5px] transition-colors",
                  range === option.id
                    ? "bg-[var(--color-surface-3)] text-[var(--color-ink)]"
                    : "text-[var(--color-ink-3)] hover:text-[var(--color-ink-2)]",
                )}
              >
                {option.label}
              </button>
            ))}
          </div>

          <div className="ml-auto flex items-center gap-3">
            <LivePill state={streamState} />
            <button
              onClick={() => setCommandOpen(true)}
              className="hidden items-center gap-2 rounded-[5px] border border-[var(--color-line-strong)] px-2 py-1 text-[11.5px] text-[var(--color-ink-3)] hover:text-[var(--color-ink-2)] sm:flex"
            >
              Search or jump
              <Kbd>⌘K</Kbd>
            </button>
            <span className="hidden truncate font-mono text-[10.5px] text-[var(--color-ink-3)] sm:inline" title={session?.projectName}>
              {session?.projectName ?? "no project"}
            </span>
          </div>
        </header>

        <main className="min-w-0 flex-1">{children}</main>
      </div>

      <CommandPalette open={commandOpen} onClose={() => setCommandOpen(false)} />
    </div>
  );
}
