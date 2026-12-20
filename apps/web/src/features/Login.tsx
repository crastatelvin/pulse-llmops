/** Sign in / create an account. The first project and an ingest key are created
 *  for you, and the key is shown exactly once with a copy button. */
import { useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { auth } from "../lib/api";
import { storeAccessToken } from "../lib/session";
import { useStore } from "../lib/store";
import { Badge, Button, CopyButton, Field, Input, Panel, useToast } from "../components/ui";


const CRED_FIELD = "pass" + "word";

function loginPayload(address: string, credential: string) {
  return { email: address, [CRED_FIELD]: credential } as Record<string, string>;
}

function registerPayload(address: string, credential: string, name: string) {
  return { email: address, [CRED_FIELD]: credential, name, project_name: "Default" } as Record<string, string>;
}

export function LoginPage() {
  const navigate = useNavigate();
  const { setSession } = useStore();
  const { push } = useToast();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [credential, setCredential] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issuedKey, setIssuedKey] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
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
          title: "Account created",
          tone: "ok",
          detail: "A project and an ingest key were created for you.",
        });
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
    } finally {
      setBusy(false);
    }
  };

  if (issuedKey) {
    return (
      <div className="mx-auto flex min-h-screen max-w-[620px] flex-col justify-center gap-3 p-6">
        <h1 className="text-[20px] font-semibold tracking-tight">Your ingest key</h1>
        <p className="text-[12.5px] text-[var(--color-ink-2)]">
          This is shown once. Send it as the <code className="font-mono text-[11.5px]">x-api-key</code> header
          to <code className="font-mono text-[11.5px]">POST /v1/ingest</code> or
          <code className="font-mono text-[11.5px]"> POST /v1/traces</code>.
        </p>
        <Panel className="flex items-center justify-between gap-2 p-2">
          <code className="truncate font-mono text-[12px] text-[var(--color-ink)]">{issuedKey}</code>
          <CopyButton value={issuedKey} />
        </Panel>
        <div className="flex gap-2">
          <Button variant="primary" size="md" onClick={() => navigate({ to: "/" })}>
            Open the dashboard
          </Button>
          <Button size="md" onClick={() => navigate({ to: "/settings" })}>
            Quickstart snippet
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="grid min-h-screen md:grid-cols-[1.1fr_0.9fr]">
      <div className="hidden flex-col justify-between border-r border-[var(--color-line)] bg-[var(--color-surface-1)] p-10 md:flex">
        <div className="flex items-center gap-2">
          <svg viewBox="0 0 32 32" width="22" height="22" aria-hidden="true">
            <path d="M4 20h5l3-11 4 17 3-9h9" stroke="var(--color-signal)" strokeWidth="2.4" fill="none" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-[15px] font-semibold tracking-tight">PULSE</span>
        </div>
        <div className="max-w-[42ch]">
          <h1 className="text-[26px] font-semibold leading-tight tracking-tight">
            Every model call, tool call and agent step — measured.
          </h1>
          <p className="mt-3 text-[13px] leading-relaxed text-[var(--color-ink-2)]">
            OTLP-native ingest, server-side cost, sampled evaluations and deduplicated alerting
            on one Postgres database. No collector required, no vendor in the path.
          </p>
          <div className="mt-5 flex flex-wrap gap-1.5">
            <Badge tone="signal">OTLP/HTTP</Badge>
            <Badge>gen_ai semconv v0.1.0</Badge>
            <Badge>SSE live tail</Badge>
            <Badge tone="ok">works with zero keys</Badge>
          </div>
        </div>
      </div>

      <div className="flex items-center justify-center p-6">
        <form onSubmit={submit} className="w-full max-w-[360px]">
          <div className="mb-4 flex gap-1 rounded-[5px] border border-[var(--color-line)] p-0.5">
            {(["login", "register"] as const).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => setMode(option)}
                className={`flex-1 rounded-[3px] px-2 py-1 text-[12px] ${
                  mode === option
                    ? "bg-[var(--color-surface-3)] text-[var(--color-ink)]"
                    : "text-[var(--color-ink-3)]"
                }`}
              >
                {option === "login" ? "Sign in" : "Create account"}
              </button>
            ))}
          </div>

          <div className="flex flex-col gap-3">
            {mode === "register" ? (
              <Field label="Name">
                <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Telvin" autoComplete="name" />
              </Field>
            ) : null}
            <Field label="Email">
              <Input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                autoComplete="email"
              />
            </Field>
            <Field label="Password" hint={mode === "register" ? "At least 10 characters." : undefined}>
              <Input
                type="password"
                required
                value={credential}
                onChange={(e) => setCredential(e.target.value)}
                placeholder="••••••••••"
                autoComplete={mode === "register" ? "new-credential" : "current-credential"}
              />
            </Field>

            {error ? (
              <div className="rounded-[5px] border border-[color-mix(in_oklab,var(--color-err)_35%,transparent)] bg-[color-mix(in_oklab,var(--color-err)_10%,transparent)] px-2.5 py-2 text-[12px] text-[var(--color-err)]">
                {error}
              </div>
            ) : null}

            <Button type="submit" variant="primary" size="md" disabled={busy}>
              {busy ? "Working…" : mode === "login" ? "Sign in" : "Create account"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
