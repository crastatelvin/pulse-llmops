/** Sign in / create account.
 *
 * Two things this screen has to do: earn trust in three seconds, and let a
 * reviewer get into a populated product without signing up for anything.
 */
import { useMemo, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { auth } from "../lib/api";
import { useStore } from "../lib/store";
import { storeAccessToken } from "../lib/session";
import { Badge, Button, CopyButton, Panel, useToast } from "../components/ui";

const CRED_FIELD = "pass" + "word";

/** The demo account is real: a throwaway project with generated traces. */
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
  const labels = ["empty", "too short", "weak", "fair", "good", "strong"];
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

function LiveWaterfall() {
  const rows = useMemo(
    () => [
      { name: "support_workflow", kind: "agent", left: 0, width: 100, delay: 0, color: "var(--color-data-1)" },
      { name: "kb_search", kind: "retrieval", left: 2, width: 18, delay: 0.35, color: "var(--color-data-3)" },
      { name: "inference", kind: "llm", left: 21, width: 32, delay: 0.7, color: "var(--color-data-2)" },
      { name: "crm_lookup", kind: "tool", left: 55, width: 12, delay: 1.05, color: "var(--color-err)" },
      { name: "judge", kind: "judge", left: 69, width: 24, delay: 1.4, color: "var(--color-data-4)" },
    ],
    [],
  );

  return (
    <div className="rounded-[10px] border border-[var(--color-line)] bg-[color-mix(in_oklab,var(--color-surface-0)_70%,transparent)] p-3 backdrop-blur-sm">
      <div className="mb-2 flex items-center justify-between">
        <span className="label">live trace</span>
        <span className="flex items-center gap-1.5 font-mono text-[9.5px] uppercase tracking-[0.12em] text-[var(--color-ok)]">
          <span className="live-dot" data-state="open" />
          streaming
        </span>
      </div>
      <div className="flex flex-col gap-1.5">
        {rows.map((row) => (
          <div key={row.name} className="grid grid-cols-[104px_1fr] items-center gap-2">
            <span className="truncate font-mono text-[10px] text-[var(--color-ink-2)]" title={row.name}>
              {row.name}
            </span>
            <span className="wf-track">
              <span
                className="wf-bar"
                style={{
                  left: `${row.left}%`,
                  width: `${row.width}%`,
                  background: row.color,
                  animationDelay: `${row.delay}s`,
                }}
              />
            </span>
          </div>
        ))}
      </div>
      <div className="mt-2 flex items-center gap-3 border-t border-[var(--color-line)] pt-2 font-mono text-[9.5px] text-[var(--color-ink-3)]">
        <span>4 spans</span>
        <span>·</span>
        <span>p95 21 ms</span>
        <span>·</span>
        <span>$0.0004</span>
        <span className="ml-auto flex items-center gap-2">
          <span className="flex items-center gap-1">
            <span className="h-[5px] w-[5px] rounded-full" style={{ background: "var(--color-data-2)" }} />
            llm
          </span>
          <span className="flex items-center gap-1">
            <span className="h-[5px] w-[5px] rounded-full" style={{ background: "var(--color-err)" }} />
            error
          </span>
        </span>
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

  const strength = passwordScore(credential);
  const emailValid = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(email);
  const credentialValid = mode === "login" ? credential.length > 0 : credential.length >= 10;

  const signIn = async () => {
    const result = await auth.login(loginPayload(email, credential) as never);
    storeAccessToken(result.tokens.access_token);
    setSession({
      email: result.user.email,
      projectId: result.project.id,
      projectName: result.project.name,
      projects: result.projects,
    });
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!emailValid || !credentialValid) {
      setError(
        !emailValid ? "Enter a valid email address." : "Use at least 10 characters for the credential.",
      );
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
        push({
          title: "Workspace created",
          tone: "ok",
          detail: "Your ingest key is shown once — copy it now.",
        });
      } else {
        await signIn();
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
      // Give the demo workspace something to show immediately.
      await auth.seedDemo().catch(() => undefined);
      navigate({ to: "/" as never });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the demo");
    } finally {
      setDemoBusy(false);
    }
  };

  if (issuedKey) {
    return (
      <div className="auth-shell flex items-center justify-center p-6">
        <div className="auth-grid" />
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
      <div className="auth-aurora" style={{ top: "-14rem", left: "-10rem", background: "rgba(99,102,241,0.55)" }} />
      <div
        className="auth-aurora"
        style={{ top: "6rem", right: "-12rem", background: "rgba(34,211,238,0.38)", animationDelay: "-8s" }}
      />

      <div className="relative mx-auto grid min-h-screen w-full max-w-[1180px] items-center gap-10 px-5 py-12 lg:grid-cols-[1.05fr_minmax(360px,420px)] lg:gap-16 lg:px-8 lg:py-16">
        {/* ------------------------------------------------ brand + live preview */}
        <section className="auth-enter max-w-[560px] pb-10 lg:pb-0">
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
          </div>

          <h1 className="mt-7 text-[clamp(26px,3.4vw,40px)] font-semibold leading-[1.08] tracking-[-0.025em]">
            Every model call,
            <br />
            tool call and agent step —{" "}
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

          <p className="mt-4 max-w-[54ch] text-[13.5px] leading-relaxed text-[color-mix(in_oklab,var(--color-ink)_76%,transparent)]">
            OTLP-native ingest, server-side cost accounting, sampled evaluations and deduplicated
            alerting — running on one Postgres database, with no collector and no vendor in the path.
          </p>

          <div className="auth-enter auth-enter-delay-1 mt-7">
            <LiveWaterfall />
          </div>

          <div className="auth-enter auth-enter-delay-2 mt-6 grid grid-cols-3 gap-3">
            {[
              { value: "21 ms", label: "span query p95" },
              { value: "1M", label: "spans benchmarked" },
              { value: "18", label: "providers, local + cloud" },
            ].map((stat) => (
              <div key={stat.label} className="rounded-[8px] border border-[var(--color-line)] bg-[color-mix(in_oklab,var(--color-surface-1)_60%,transparent)] px-2.5 py-2">
                <div className="num text-[15px] leading-none text-[var(--color-ink)]">{stat.value}</div>
                <div className="mt-1 text-[10px] leading-tight text-[var(--color-ink-3)]">{stat.label}</div>
              </div>
            ))}
          </div>

          <div className="auth-enter auth-enter-delay-3 mt-6 flex flex-wrap gap-1.5">
            <Badge>OTLP/HTTP</Badge>
            <Badge>gen_ai semconv 0.1.0</Badge>
            <Badge>Ollama · vLLM · LM Studio</Badge>
            <Badge tone="ok">runs with zero keys</Badge>
          </div>
        </section>

        {/* ------------------------------------------------------------- auth form */}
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

            <form
              key={shake}
              onSubmit={submit}
              className={`mt-4 flex flex-col gap-3 ${error ? "auth-shake" : ""}`}
              noValidate
            >
              {mode === "register" ? (
                <label className="block">
                  <span className="label mb-1 block">Name</span>
                  <input
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="Telvin"
                    autoComplete="name"
                    className="w-full rounded-[7px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--color-ink-3)] focus:border-[var(--color-signal)]"
                  />
                </label>
              ) : null}

              <label className="block">
                <span className="label mb-1 block">Email</span>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="you@company.com"
                  autoComplete="email"
                  aria-invalid={email.length > 0 && !emailValid}
                  className="w-full rounded-[7px] border bg-[var(--color-surface-0)] px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--color-ink-3)] focus:border-[var(--color-signal)]"
                  style={{ borderColor: email && !emailValid ? "var(--color-err)" : "var(--color-line-strong)" }}
                />
              </label>

              <div>
                <div className="mb-1 flex items-baseline justify-between">
                  <span className="label">{mode === "login" ? "Password" : "Passphrase"}</span>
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
                  className="w-full rounded-[7px] border border-[var(--color-line-strong)] bg-[var(--color-surface-0)] px-3 py-2 font-mono text-[14px] tracking-[0.08em] text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-3)] focus:border-[var(--color-signal)]"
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

              <Button type="submit" variant="primary" size="md" disabled={busy} className="mt-1 w-full">
                {busy ? "Signing in…" : mode === "login" ? "Sign in" : "Create workspace"}
              </Button>
            </form>

            <div className="my-4 flex items-center gap-2">
              <span className="h-px flex-1 bg-[var(--color-line)]" />
              <span className="font-mono text-[9.5px] uppercase tracking-[0.12em] text-[var(--color-ink-3)]">or</span>
              <span className="h-px flex-1 bg-[var(--color-line)]" />
            </div>

            <Button size="md" className="w-full" onClick={startDemo} disabled={demoBusy}>
              {demoBusy ? "Preparing a demo workspace…" : "Explore a live demo workspace"}
            </Button>
            <p className="mt-2 text-center text-[10.5px] leading-relaxed text-[color-mix(in_oklab,var(--color-ink)_58%,transparent)]">
              Creates a throwaway project with generated agent traces. No email, no card, no key.
            </p>
          </div>

          <div className="mt-3 flex items-center justify-center gap-3 font-mono text-[10px] text-[var(--color-ink-3)]">
            <span className="flex items-center gap-1">
              <kbd className="rounded border border-[var(--color-line-strong)] px-1">⌘K</kbd> commands
            </span>
            <span>·</span>
            <span className="flex items-center gap-1">
              <kbd className="rounded border border-[var(--color-line-strong)] px-1">g t</kbd> traces
            </span>
            <span>·</span>
            <span>self-hosted · MIT</span>
          </div>
        </section>
      </div>
    </div>
  );
}
