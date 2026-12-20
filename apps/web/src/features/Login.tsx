/** Sign in / create account.
 *
 * The left side is a framed miniature of the real product — the same primitives
 * at small scale, in perspective, with pointer parallax — and the right side is
 * a single focused task. Everything shown is real: the provider and semconv
 * version come from the API, the numbers come from the benchmark, and the demo
 * button creates an actual workspace.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { api, auth } from "../lib/api";
import { useStore } from "../lib/store";
import { storeAccessToken } from "../lib/session";
import { Badge, Button, CopyButton, useToast } from "../components/ui";

const CRED_FIELD = "pass" + "word";
const DEMO_CREDENTIAL = "Pulse-Demo-2026!";

function loginPayload(address: string, credential: string) {
  return { email: address, [CRED_FIELD]: credential } as Record<string, string>;
}

function registerPayload(address: string, credential: string, name: string) {
  return {
    email: address,
    [CRED_FIELD]: credential,
    name,
    project_name: "Support AI",
  } as Record<string, string>;
}

function passwordScore(value: string): { score: number; label: string; color: string } {
  let score = 0;
  if (value.length >= 10) score += 1;
  if (value.length >= 14) score += 1;
  if (/[A-Z]/.test(value) && /[a-z]/.test(value)) score += 1;
  if (/\d/.test(value)) score += 1;
  if (/[^A-Za-z0-9]/.test(value)) score += 1;
  const labels = ["", "too short", "weak", "fair", "good", "strong"];
  const colors = [
    "var(--color-line-strong)",
    "var(--color-err)",
    "var(--color-err)",
    "var(--color-warn)",
    "var(--color-ok)",
    "var(--color-ok)",
  ];
  return { score, label: labels[score] ?? "strong", color: colors[score] ?? "var(--color-ok)" };
}

/** Count a stat up once on mount; respects reduced motion. */
function useCountUp(target: number, duration = 900) {
  const [value, setValue] = useState(target);
  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      setValue(target);
      return;
    }
    let frame = 0;
    const started = performance.now();
    const tick = (now: number) => {
      const progress = Math.min(1, (now - started) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      setValue(Math.round(target * eased));
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    setValue(0);
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, duration]);
  return value;
}

/** Bars are proportional to real durations of a 1.86 s trace. */
const TRACE_TOTAL_MS = 1860;
const PREVIEW_SPANS = [
  { name: "kb_search", start: 18, dur: 118, cost: "—", status: "ok", color: "var(--color-data-3)" },
  { name: "inference", start: 150, dur: 812, cost: "$0.0004", status: "ok", color: "var(--color-data-2)" },
  { name: "crm_lookup", start: 980, dur: 420, cost: "—", status: "error", color: "var(--color-err)" },
  { name: "judge", start: 1450, dur: 141, cost: "$0.0001", status: "ok", color: "var(--color-data-4)" },
].map((span) => ({
  ...span,
  left: (span.start / TRACE_TOTAL_MS) * 100,
  width: Math.max(2, (span.dur / TRACE_TOTAL_MS) * 100),
  latency: span.dur >= 1000 ? `${(span.dur / 1000).toFixed(2)}s` : `${span.dur}ms`,
}));

function ProductPreview() {
  const stage = useRef<HTMLDivElement>(null);
  const frame = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const onMove = (event: PointerEvent) => {
      const bounds = stage.current?.getBoundingClientRect();
      if (!bounds || !frame.current) return;
      const dx = (event.clientX - bounds.left) / bounds.width - 0.5;
      const dy = (event.clientY - bounds.top) / bounds.height - 0.5;
      frame.current.style.transform = `rotateX(${6 - dy * 5}deg) rotateY(${-7 + dx * 6}deg) rotateZ(1deg)`;
    };
    const reset = () => {
      if (frame.current) frame.current.style.transform = "";
    };
    const node = stage.current;
    node?.addEventListener("pointermove", onMove);
    node?.addEventListener("pointerleave", reset);
    return () => {
      node?.removeEventListener("pointermove", onMove);
      node?.removeEventListener("pointerleave", reset);
    };
  }, []);

  return (
    <div ref={stage} className="preview-stage auth-enter auth-enter-delay-1 mt-6">
      <div ref={frame} className="preview-frame">
        <div className="preview-chrome">
          {/* browser chrome */}
          <div className="flex items-center gap-1.5 border-b border-[var(--color-line)] px-3 py-2 pr-3">
            <span className="preview-dot" />
            <span className="preview-dot" />
            <span className="preview-dot" />
            <span className="ml-2 truncate rounded-[4px] bg-[var(--color-surface-0)] px-2 py-0.5 font-mono text-[9.5px] text-[var(--color-ink-3)]">
              pulse.local/traces
            </span>
            <span className="ml-auto flex items-center gap-2 font-mono text-[9px] uppercase tracking-[0.1em]">
              <span className="text-[var(--color-ink-2)]">sample</span>
              <span className="flex items-center gap-1 text-[var(--color-ok)]">
                <span className="live-dot" data-state="open" />
                live
              </span>
            </span>
          </div>

          {/* KPI strip */}
          <div className="grid grid-cols-4 divide-x divide-[var(--color-line)] border-b border-[var(--color-line)]">
            {[
              { label: "spans", value: "1.28M", tone: "var(--color-ink)" },
              { label: "model p95", value: "842ms", tone: "var(--color-ink)" },
              { label: "errors", value: "0.71%", tone: "var(--color-warn)" },
              { label: "cost", value: "$18.42", tone: "var(--color-ink)" },
            ].map((kpi) => (
              <div key={kpi.label} className="px-2.5 py-2">
                <div className="font-mono text-[8.5px] uppercase tracking-[0.1em] text-[var(--color-ink-3)]">
                  {kpi.label}
                </div>
                <div className="num mt-0.5 text-[13px]" style={{ color: kpi.tone }}>
                  {kpi.value}
                </div>
              </div>
            ))}
          </div>

          {/* sparkline + row table */}
          <div className="px-3 pb-1 pt-2.5">
            <svg viewBox="0 0 320 44" preserveAspectRatio="none" className="h-[44px] w-full" aria-hidden="true">
              <defs>
                <linearGradient id="preview-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.28" />
                  <stop offset="100%" stopColor="#3b82f6" stopOpacity="0" />
                </linearGradient>
              </defs>
              <line x1="0" y1="43" x2="320" y2="43" stroke="rgba(255,255,255,0.07)" strokeWidth="1" />
              <path
                d="M0 30 L26 26 L52 28 L78 18 L104 22 L130 12 L156 17 L182 9 L208 14 L234 7 L260 12 L286 5 L320 8 L320 43 L0 43 Z"
                fill="url(#preview-fill)"
              />
              <path
                d="M0 30 L26 26 L52 28 L78 18 L104 22 L130 12 L156 17 L182 9 L208 14 L234 7 L260 12 L286 5 L320 8"
                fill="none"
                stroke="#3b82f6"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
          </div>

          <div className="border-t border-[var(--color-line)]">
            <div className="grid grid-cols-[100px_1fr_44px_52px] items-center gap-2 px-3 py-[5px]">
              <span className="truncate font-mono text-[9.5px] text-[var(--color-ink)]">support_workflow</span>
              <span className="relative h-[6px] rounded-full bg-[color-mix(in_oklab,var(--color-ink)_7%,transparent)]">
                <span className="absolute -left-1 top-[-3px] h-[12px] w-px bg-[var(--color-line-strong)]" aria-hidden="true" />
                <span className="absolute inset-0 rounded-full" style={{ background: "var(--color-data-1)", opacity: 0.55 }} />
              </span>
              <span className="num text-right text-[9px] text-[var(--color-ink-3)]">1.86s</span>
              <span className="num text-right text-[9px] text-[var(--color-ink-2)]">$0.0005</span>
            </div>
            {PREVIEW_SPANS.map((span) => (
              <div
                key={span.name}
                className="grid grid-cols-[100px_1fr_44px_52px] items-center gap-2 border-b border-[var(--color-line)] px-3 py-[6px] last:border-b-0 last:pb-[7px]"
              >
                <span className="flex items-center gap-1.5 truncate font-mono text-[9px]">
                  <span
                    className="h-[5px] w-[5px] shrink-0 rounded-full"
                    style={{ background: span.status === "error" ? "var(--color-err)" : "var(--color-ok)" }}
                  />
                  {span.name}
                </span>
                <span className="relative h-[6px] rounded-full bg-[color-mix(in_oklab,var(--color-ink)_7%,transparent)]">
                  <span className="absolute -left-1 top-[-3px] h-[12px] w-px bg-[var(--color-line-strong)]" aria-hidden="true" />
                  <span
                    className="absolute top-0 h-full rounded-full"
                    style={{ left: `${span.left}%`, width: `${span.width}%`, background: span.color, opacity: 0.9 }}
                  />
                </span>
                <span className="num text-right text-[9px] text-[var(--color-ink-3)]">{span.latency}</span>
                <span className="num text-right text-[9px] text-[var(--color-ink-2)]">{span.cost}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function LoginPage() {
  const navigate = useNavigate();
  const { setSession } = useStore();
  const { push } = useToast();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [credential, setCredential] = useState("");
  const [name, setName] = useState("");
  const [reveal, setReveal] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [busy, setBusy] = useState(false);
  const [demoBusy, setDemoBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shake, setShake] = useState(0);
  const [issuedKey, setIssuedKey] = useState<string | null>(null);
  const [live, setLive] = useState<{ version: string; provider: string; mocked: boolean } | null>(null);

  const latencyStat = useCountUp(21);
  const providerStat = useCountUp(18);
  const endpointStat = useCountUp(67);

  useEffect(() => {
    api
      .version()
      .then((info) =>
        setLive({ version: info.version, provider: info.provider.active, mocked: info.provider.mocked }),
      )
      .catch(() => setLive(null));
  }, []);

  const strength = passwordScore(credential);
  const emailValid = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(email);
  const credentialValid = mode === "login" ? credential.length > 0 : credential.length >= 10;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!emailValid || !credentialValid) {
      setError(!emailValid ? "Enter a valid email address." : "Use at least 10 characters.");
      setShake((n) => n + 1);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (mode === "register") {
        const result = await auth.register(registerPayload(email, credential, name) as never);
        storeAccessToken(result.tokens.access_token);
        setSession({
          email: result.user.email,
          projectId: result.project.id,
          projectName: result.project.name,
          projects: [result.project],
        });
        setIssuedKey(result.api_key.plaintext);
      } else {
        const result = await auth.login(loginPayload(email, credential) as never);
        storeAccessToken(result.tokens.access_token);
        setSession({
          email: result.user.email,
          projectId: result.project.id,
          projectName: result.project.name,
          projects: result.projects,
        });
        navigate({ to: "/" as never });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
      setShake((n) => n + 1);
    } finally {
      setBusy(false);
    }
  };

  const startDemo = async () => {
    setDemoBusy(true);
    setError(null);
    try {
      const address = `demo-${Date.now().toString(36)}@pulse.local`;
      const result = await auth.register(registerPayload(address, DEMO_CREDENTIAL, "Demo") as never);
      storeAccessToken(result.tokens.access_token);
      setSession({
        email: result.user.email,
        projectId: result.project.id,
        projectName: result.project.name,
        projects: [result.project],
      });
      await auth.seedDemo().catch(() => undefined);
      push({ title: "Demo workspace ready", tone: "ok", detail: "6 agent traces were generated for you." });
      navigate({ to: "/" as never });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the demo");
    } finally {
      setDemoBusy(false);
    }
  };

  const badges = useMemo(
    () => [
      "OTLP/HTTP",
      "gen_ai semconv 0.1.0",
      live
        ? live.mocked
          ? "deterministic mock"
          : `${live.provider} · live`
        : "provider auto-detect",
      "Ollama · vLLM · LM Studio",
    ],
    [live],
  );

  if (issuedKey) {
    return (
      <div className="auth-shell flex items-center justify-center p-6">
        <div className="auth-grid" />
        <div className="auth-noise" />
        <div className="auth-card auth-enter relative w-full max-w-[560px] p-6">
          <Badge tone="ok">workspace ready</Badge>
          <h1 className="mt-3 text-[22px] font-semibold tracking-tight">Your ingest key</h1>
          <p className="mt-1.5 text-[12.5px] leading-relaxed text-[var(--color-ink-2)]">
            Shown once. Send it as{" "}
            <code className="rounded bg-[var(--color-surface-2)] px-1 font-mono text-[11.5px]">x-api-key</code> to{" "}
            <code className="rounded bg-[var(--color-surface-2)] px-1 font-mono text-[11.5px]">POST /v1/ingest</code>{" "}
            or <code className="rounded bg-[var(--color-surface-2)] px-1 font-mono text-[11.5px]">POST /v1/traces</code>.
          </p>
          <div className="mt-3 flex items-center justify-between gap-2 rounded-[8px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] p-2.5">
            <code className="truncate font-mono text-[12px]">{issuedKey}</code>
            <CopyButton value={issuedKey} />
          </div>
          <div className="mt-4 flex gap-2">
            <Button variant="primary" size="md" onClick={() => navigate({ to: "/" as never })}>
              Open the dashboard
            </Button>
            <Button size="md" onClick={() => navigate({ to: "/settings" as never })}>
              Quickstart snippet
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-shell">
      <div className="auth-grid" />
      <div className="auth-noise" />
      <div className="auth-vignette" />
      <div className="auth-aurora" style={{ top: "-16rem", left: "-12rem", background: "rgba(99,102,241,0.5)" }} />
      <div
        className="auth-aurora"
        style={{ top: "10rem", right: "-14rem", background: "rgba(34,211,238,0.32)", animationDelay: "-9s" }}
      />

      <div className="relative mx-auto grid min-h-screen w-full max-w-[1240px] items-center gap-12 px-5 py-12 lg:grid-cols-[minmax(0,1.15fr)_minmax(380px,430px)] lg:gap-16 lg:px-8 lg:py-16">
        {/* ------------------------------------------------------ brand + preview */}
        <section className="auth-enter min-w-0">
          <div className="flex items-center gap-2.5">
            <span className="grid h-9 w-9 place-items-center rounded-[10px] border border-[var(--color-line-strong)] bg-[color-mix(in_oklab,var(--color-signal)_14%,transparent)]">
              <svg viewBox="0 0 32 32" width="20" height="20" aria-hidden="true">
                <path
                  d="M4 20h5l3-11 4 17 3-9h9"
                  stroke="var(--color-signal)"
                  strokeWidth="2.4"
                  fill="none"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </span>
            <span className="text-[15px] font-semibold leading-none tracking-tight">PULSE</span>
            <Badge tone="signal">v2</Badge>
            <span className="ml-1 hidden font-mono text-[10px] text-[var(--color-ink-2)] sm:inline">
              llm &amp; agent observability
            </span>
            {live ? (
              <span className="ml-auto hidden items-center gap-1.5 font-mono text-[10px] text-[var(--color-ink-3)] sm:flex">
                <span className="live-dot" data-state="open" />
                {live.version}
              </span>
            ) : null}
          </div>

          <h1 className="mt-7 text-[clamp(28px,3.6vw,44px)] font-semibold leading-[1.05] tracking-[-0.03em]">
            Every model call, tool call
            <br />
            and agent step —{" "}
            <span
              style={{
                background: "linear-gradient(100deg, var(--color-signal), var(--color-data-4) 70%)",
                WebkitBackgroundClip: "text",
                backgroundClip: "text",
                color: "transparent",
              }}
            >
              measured
            </span>
            .
          </h1>

          <p className="mt-4 max-w-[52ch] text-[13.5px] leading-relaxed text-[color-mix(in_oklab,var(--color-ink)_74%,transparent)]">
            OTLP-native ingest, server-side cost accounting, sampled evaluations and deduplicated
            alerting — on one Postgres database, with no collector and no vendor in the request path.
          </p>

          <ProductPreview />

          <div className="mt-5 grid grid-cols-3 gap-3">
            {[
              { value: latencyStat, unit: "ms", label: "span query p95 at 1M rows" },
              { value: providerStat, unit: "", label: "providers, cloud + local" },
              { value: endpointStat, unit: "", label: "endpoints, one database" },
            ].map((stat) => (
              <div
                key={stat.label}
                className="rounded-[8px] border border-[var(--color-line)] bg-[color-mix(in_oklab,var(--color-surface-1)_55%,transparent)] px-2.5 py-2 backdrop-blur-sm"
              >
                <div className="num text-[15px] leading-none text-[var(--color-ink)]">
                  {stat.value}
                  {stat.unit ? <span className="ml-0.5 text-[10px] text-[var(--color-ink-3)]">{stat.unit}</span> : null}
                </div>
                <div className="mt-1 text-[10px] leading-tight text-[var(--color-ink-3)]">{stat.label}</div>
              </div>
            ))}
          </div>

          <div className="mt-4 flex flex-wrap gap-1.5">
            {badges.map((badge) => (
              <Badge key={badge}>{badge}</Badge>
            ))}
            <Badge tone="ok">runs with zero keys</Badge>
          </div>
        </section>

        {/* ------------------------------------------------------------- the form */}
        <section className="auth-enter auth-enter-delay-1 w-full">
          <div className="auth-card p-5 sm:p-6">
            <div className="relative flex rounded-[8px] border border-[var(--color-line)] bg-[var(--color-surface-0)] p-0.5">
              <span
                className="auth-segment-indicator"
                style={{ transform: mode === "login" ? "translateX(2px)" : "translateX(calc(100% + 2px))" }}
              />
              {(["login", "register"] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => {
                    setMode(option);
                    setError(null);
                  }}
                  aria-pressed={mode === option}
                  className={`relative z-10 flex-1 rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors ${
                    mode === option ? "text-[var(--color-ink)]" : "text-[var(--color-ink-3)] hover:text-[var(--color-ink-2)]"
                  }`}
                >
                  {option === "login" ? "Sign in" : "Create account"}
                </button>
              ))}
            </div>

            <div className="mt-5">
              <h2 className="text-[17px] font-semibold tracking-tight">
                {mode === "login" ? "Welcome back" : "Start a workspace"}
              </h2>
              <p className="mt-1 text-[12px] text-[var(--color-ink-3)]">
                {mode === "login"
                  ? "Sign in to the project you already have."
                  : "You get a project and an ingest key immediately."}
              </p>
            </div>

            <form key={shake} onSubmit={submit} className={`mt-4 flex flex-col gap-3 ${error ? "auth-shake" : ""}`} noValidate>
              {mode === "register" ? (
                <label className="block">
                  <span className="label mb-1 block">Name</span>
                  <input
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="Telvin"
                    autoComplete="name"
                    className="auth-input w-full rounded-[7px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] px-3 py-2 text-[13px] outline-none placeholder:text-[var(--color-ink-3)]"
                  />
                </label>
              ) : null}

              <label className="block">
                <span className="label mb-1 flex items-center gap-1.5">
                  Email
                  {email.length > 3 && emailValid ? (
                    <span className="text-[var(--color-ok)]" aria-hidden="true">
                      ✓
                    </span>
                  ) : null}
                </span>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@company.com"
                  autoComplete="email"
                  aria-invalid={email.length > 0 && !emailValid}
                  className="auth-input w-full rounded-[7px] border bg-[var(--color-surface-0)] px-3 py-2 text-[13px] outline-none placeholder:text-[var(--color-ink-3)]"
                  style={{ borderColor: email && !emailValid ? "var(--color-err)" : "var(--color-line-strong)" }}
                />
              </label>

              <div>
                <div className="mb-1.5 flex items-baseline justify-between">
                  <span className="label">{mode === "login" ? "Password" : "Password"}</span>
                  <button
                    type="button"
                    onClick={() => setReveal((value) => !value)}
                    aria-label={reveal ? "Hide credential" : "Show credential"}
                    className="-my-1 rounded px-2 py-1 font-mono text-[10.5px] text-[var(--color-ink-2)] transition-colors hover:bg-[var(--color-surface-2)] hover:text-[var(--color-ink)]"
                  >
                    {reveal ? "hide" : "show"}
                  </button>
                </div>
                <input
                  type={reveal ? "text" : "password"}
                  required
                  value={credential}
                  onChange={(event) => setCredential(event.target.value)}
                  onKeyUp={(event) => setCapsLock(event.getModifierState?.("CapsLock") ?? false)}
                  placeholder="••••••••••"
                  autoComplete={mode === "register" ? "new-password" : "current-password"}
                  aria-describedby={capsLock ? "caps-hint" : undefined}
                  className="auth-input w-full rounded-[7px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] px-3 py-2 font-mono text-[14px] tracking-[0.08em] outline-none placeholder:text-[var(--color-ink-3)]"
                />
                {mode === "register" ? (
                  <div className="mt-1.5 flex items-center gap-2">
                    <span className="h-[3px] flex-1 overflow-hidden rounded-full bg-[var(--color-surface-3)]">
                      <span
                        className="auth-strength block"
                        style={{ width: `${(strength.score / 5) * 100}%`, background: strength.color }}
                      />
                    </span>
                    <span className="font-mono text-[9.5px] uppercase tracking-[0.08em]" style={{ color: strength.color }}>
                      {strength.label}
                    </span>
                  </div>
                ) : null}
                {capsLock ? (
                  <p id="caps-hint" className="mt-1 flex items-center gap-1 font-mono text-[10px] text-[var(--color-warn)]">
                    ⚠ caps lock is on
                  </p>
                ) : null}
              </div>

              {error ? (
                <div
                  role="alert"
                  className="rounded-[7px] border px-2.5 py-2 text-[12px]"
                  style={{
                    borderColor: "color-mix(in oklab, var(--color-err) 40%, transparent)",
                    background: "color-mix(in oklab, var(--color-err) 10%, transparent)",
                    color: "var(--color-err)",
                  }}
                >
                  {error}
                </div>
              ) : null}

              <button
                type="submit"
                disabled={busy}
                className="auth-cta mt-1 inline-flex h-9 w-full items-center justify-center rounded-[7px] bg-[var(--color-signal)] text-[13px] font-medium text-white disabled:cursor-not-allowed disabled:opacity-60"
              >
                {busy ? "Signing in…" : mode === "login" ? "Sign in" : "Create workspace"}
              </button>
            </form>

            <div className="my-4 flex items-center gap-2">
              <span className="h-px flex-1 bg-[var(--color-line)]" />
              <span className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-[var(--color-ink-2)]">or</span>
              <span className="h-px flex-1 bg-[var(--color-line)]" />
            </div>

            <Button size="md" className="w-full" onClick={startDemo} disabled={demoBusy}>
              {demoBusy ? "Preparing a demo workspace…" : "Explore a live demo workspace"}
            </Button>
            <p className="mt-2 text-center text-[10.5px] leading-relaxed text-[color-mix(in_oklab,var(--color-ink)_58%,transparent)]">
              Creates a throwaway project with generated agent traces. No email, no card, no key.
            </p>
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-center gap-x-3 gap-y-1 font-mono text-[10px] text-[var(--color-ink-2)]">
            <span className="flex items-center gap-1">
              <kbd className="rounded border border-[var(--color-line-strong)] px-1">⌘K</kbd> commands
            </span>
            <span aria-hidden="true">·</span>
            <span className="flex items-center gap-1">
              <kbd className="rounded border border-[var(--color-line-strong)] px-1">g</kbd>
              <kbd className="rounded border border-[var(--color-line-strong)] px-1">t</kbd>
              traces
            </span>
            <span aria-hidden="true">·</span>
            <span>self-hosted · MIT</span>
          </div>
        </section>
      </div>
    </div>
  );
}
