/** Prompts: versions, labels, runs and A/B comparison. */
import { useEffect, useMemo, useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  Input,
  JsonBlock,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  Textarea,
  useToast,
} from "../components/ui";
import {
  useAddVersion,
  useCompareVersions,
  useCreatePrompt,
  usePrompt,
  usePrompts,
  useRunPrompt,
  useSetLabel,
} from "../lib/queries";
import { ago, ms, num, usd } from "../lib/format";
import type { PromptMessage, PromptRunResult } from "../lib/api";

const LABELS = ["production", "staging", "candidate"];

export function PromptsPage() {
  const prompts = usePrompts();
  const [selected, setSelected] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [versionOpen, setVersionOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);
  const [name, setName] = useState("");
  const [messageDraft, setMessageDraft] = useState<PromptMessage[]>([
    { role: "system", content: "You are a concise support agent for {{product}}." },
    { role: "user", content: "{{input}}" },
  ]);
  const create = useCreatePrompt();
  const addVersion = useAddVersion();
  const setLabel = useSetLabel();
  const { push } = useToast();

  const items = prompts.data?.items ?? [];
  useEffect(() => {
    if (!selected && items.length) setSelected(items[0].id);
  }, [items, selected]);

  const detail = usePrompt(selected);

  return (
    <Screen>
      <CompactHeader
        title="Prompts"
        subtitle="versioned, labelled, runnable — and a run is a real trace"
        actions={<Button variant="primary" onClick={() => setCreateOpen(true)}>New prompt</Button>}
      />

      <div className="grid gap-2 lg:grid-cols-[280px_minmax(0,1fr)]">
        <Panel className="overflow-hidden">
          <PanelHeader title="Prompts" subtitle={`${items.length} total`} />
          {prompts.isLoading ? (
            <div className="p-2">
              <Skeleton className="h-20 w-full" />
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              title="No prompts yet"
              hint="Versioned prompts let you promote, roll back and A/B a change before it ships."
              action={<Button variant="primary" onClick={() => setCreateOpen(true)}>Create one</Button>}
            />
          ) : (
            <ul className="max-h-[calc(100vh-220px)] overflow-auto">
              {items.map((prompt) => (
                <li key={prompt.id}>
                  <button
                    onClick={() => setSelected(prompt.id)}
                    aria-pressed={selected === prompt.id}
                    className={`w-full border-b border-[var(--color-line)] px-3 py-2 text-left transition-colors ${
                      selected === prompt.id
                        ? "bg-[var(--color-signal-soft)] shadow-[inset_2px_0_0_var(--color-signal)]"
                        : "hover:bg-[var(--color-surface-2)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[12.5px]">{prompt.name}</span>
                      <span className="font-mono text-[10px] text-[var(--color-ink-3)]">v{prompt.version_count}</span>
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5">
                      {prompt.production_version ? (
                        <Badge tone="ok">prod v{prompt.production_version}</Badge>
                      ) : (
                        <Badge>no label</Badge>
                      )}
                      <span className="truncate text-[10.5px] text-[var(--color-ink-3)]">{prompt.description}</span>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <div className="min-w-0">
          {detail.isError ? <ErrorState error={detail.error as Error} onRetry={() => detail.refetch()} /> : null}
          {!selected ? (
            <Panel>
              <EmptyState title="Select a prompt" hint="Versions, labels, runs and A/B live here." />
            </Panel>
          ) : detail.isLoading ? (
            <Panel className="p-3">
              <Skeleton className="h-40 w-full" />
            </Panel>
          ) : detail.data ? (
            <>
              <Panel className="mb-2">
                <PanelHeader
                  title={detail.data.prompt.name}
                  subtitle={`${detail.data.versions.length} versions · created ${ago(detail.data.prompt.created_at)}`}
                  actions={
                    <>
                      <Button onClick={() => setVersionOpen(true)}>New version</Button>
                      <Button variant="primary" onClick={() => setRunOpen(true)}>Run</Button>
                    </>
                  }
                />
                <div className="border-t border-[var(--color-line)]">
                  {detail.data.versions.map((version) => {
                    const labels = detail.data!.labels.filter((label) => label.version_id === version.id);
                    return (
                      <div
                        key={version.id}
                        className="flex items-center gap-2 border-b border-[var(--color-line)] px-3 py-2 last:border-b-0"
                      >
                        <span className="font-mono text-[11px] text-[var(--color-ink-2)]">v{version.version}</span>
                        <span className="min-w-0 flex-1 truncate text-[11.5px] text-[var(--color-ink)]">
                          {version.commit_message || "(no commit message)"}
                        </span>
                        <span className="hidden gap-1 sm:flex">
                          {(version.variables ?? []).map((variable) => (
                            <Badge key={variable}>{`{{${variable}}}`}</Badge>
                          ))}
                        </span>
                        {labels.map((label) => (
                          <Badge key={label.label} tone={label.label === "production" ? "ok" : "signal"}>
                            {label.label}
                          </Badge>
                        ))}
                        <LabelPicker
                          onPick={async (label) => {
                            if (!selected) return;
                            await setLabel.mutateAsync({ id: selected, label, versionId: version.id });
                            detail.refetch();
                            prompts.refetch();
                            push({ title: `v${version.version} labelled ${label}`, tone: "ok" });
                          }}
                        />
                      </div>
                    );
                  })}
                </div>
              </Panel>

              <ABPanel promptId={selected} versions={detail.data.versions} />
            </>
          ) : null}
        </div>
      </div>

      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New prompt"
        footer={
          <>
            <Button onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={!name.trim() || create.isPending}
              onClick={async () => {
                const created = await create.mutateAsync({ name });
                setSelected(created.id);
                setCreateOpen(false);
                setName("");
                setVersionOpen(true);
              }}
            >
              Create
            </Button>
          </>
        }
      >
        <Field label="Name" hint="Use the name your code calls it by, e.g. support-reply">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="support-reply" />
        </Field>
      </Dialog>

      <Dialog
        open={versionOpen}
        onClose={() => setVersionOpen(false)}
        title="New version"
        width={620}
        footer={<Button onClick={() => setVersionOpen(false)}>Close</Button>}
      >
        <MessageEditor
          messages={messageDraft}
          onChange={setMessageDraft}
          onSubmit={async (commit) => {
            if (!selected) return;
            try {
              await addVersion.mutateAsync({
                id: selected,
                body: { messages: messageDraft, commit_message: commit },
              });
              setVersionOpen(false);
              await detail.refetch();
              await prompts.refetch();
              push({ title: "Version saved", tone: "ok", detail: commit || "no commit message" });
            } catch (error) {
              push({ title: "Could not save version", tone: "err", detail: (error as Error).message });
            }
          }}
        />
      </Dialog>

      <Dialog open={runOpen} onClose={() => setRunOpen(false)} title="Run prompt" width={640}>
        {selected ? <RunPanel promptId={selected} versions={detail.data?.versions ?? []} /> : null}
      </Dialog>
    </Screen>
  );

}

function LabelPicker({ onPick }: { onPick: (label: string) => void }) {
  return (
    <Select
      aria-label="Set label"
      style={{ width: 96, height: 24 }}
      className="py-0 text-[10.5px] leading-none"
      value=""
      onChange={(event) => {
        if (event.target.value) onPick(event.target.value);
      }}
    >
      <option value="">label…</option>
      {LABELS.map((label) => (
        <option key={label} value={label}>
          {label}
        </option>
      ))}
    </Select>
  );
}

function MessageEditor({
  messages,
  onChange,
  onSubmit,
}: {
  messages: PromptMessage[];
  onChange: (messages: PromptMessage[]) => void;
  onSubmit: (commit: string) => void;
}) {
  const [commit, setCommit] = useState("");
  return (
    <div className="flex flex-col gap-2">
      {messages.map((message, index) => (
        <div key={index} className="rounded-[6px] border border-[var(--color-line)] p-2">
          <div className="mb-1 flex items-center gap-2">
            <Select
              value={message.role}
              aria-label={`Role for message ${index + 1}`}
              style={{ width: 104, height: 26 }}
              className="py-0 text-[11px] leading-none"
              onChange={(event) => {
                const next = [...messages];
                next[index] = { ...message, role: event.target.value };
                onChange(next);
              }}
            >
              {["system", "user", "assistant"].map((role) => (
                <option key={role} value={role}>
                  {role}
                </option>
              ))}
            </Select>
            <span className="font-mono text-[10px] text-[var(--color-ink-3)]">
              {`{{variable}}`} renders from inputs
            </span>
            {messages.length > 1 ? (
              <Button
                variant="ghost"
                className="ml-auto"
                onClick={() => onChange(messages.filter((_, i) => i !== index))}
              >
                remove
              </Button>
            ) : null}
          </div>
          <Textarea
            rows={3}
            value={message.content}
            aria-label={`Content for message ${index + 1}`}
            onChange={(event) => {
              const next = [...messages];
              next[index] = { ...message, content: event.target.value };
              onChange(next);
            }}
          />
        </div>
      ))}
      <div className="flex items-center gap-2">
        <Button onClick={() => onChange([...messages, { role: "user", content: "" }])}>Add message</Button>
        <Input
          value={commit}
          onChange={(event) => setCommit(event.target.value)}
          placeholder="commit message (what changed and why)"
          className="flex-1"
        />
        <Button variant="primary" onClick={() => onSubmit(commit)} disabled={!messages.length}>
          Save version
        </Button>
      </div>
    </div>
  );
}

function RunPanel({ promptId, versions }: { promptId: string; versions: { id: string; version: number; variables?: string[] }[] }) {
  const run = useRunPrompt();
  const [versionId, setVersionId] = useState(versions[0]?.id ?? "");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const variables = useMemo(
    () => Array.from(new Set(versions.flatMap((version) => version.variables ?? []))),
    [versions],
  );
  const result: PromptRunResult | undefined = run.data;

  return (
    <div className="flex flex-col gap-2">
      <div className="grid grid-cols-2 gap-2">
        <Field label="Version">
          <Select value={versionId} onChange={(event) => setVersionId(event.target.value)}>
            {versions.map((version) => (
              <option key={version.id} value={version.id}>
                v{version.version}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Model" hint="defaults to the project provider">
          <Input value="" placeholder="auto" readOnly />
        </Field>
      </div>
      {variables.map((variable) => (
        <Field key={variable} label={variable}>
          <Input
            value={inputs[variable] ?? ""}
            onChange={(event) => setInputs((prev) => ({ ...prev, [variable]: event.target.value }))}
            placeholder={`value for {{${variable}}}`}
          />
        </Field>
      ))}
      <Button
        variant="primary"
        disabled={run.isPending}
        onClick={() => run.mutate({ id: promptId, inputs, versionId })}
      >
        {run.isPending ? "Running…" : "Run"}
      </Button>
      {result ? (
        <div className="rounded-[6px] border border-[var(--color-line)] p-2">
          <div className="flex items-center gap-2 text-[11.5px] text-[var(--color-ink-2)]">
            <Badge tone={result.mocked ? "warn" : "ok"}>{result.provider}</Badge>
            <span className="num">{ms(result.latency_ms)}</span>
            <span className="num">{usd(result.cost_usd)}</span>
            <span className="num">
              {num(result.input_tokens ?? 0)} in / {num(result.output_tokens ?? 0)} out
            </span>
          </div>
          <JsonBlock value={result.output} />
        </div>
      ) : null}
    </div>
  );
}

function ABPanel({
  promptId,
  versions,
}: {
  promptId: string;
  versions: { id: string; version: number; variables?: string[] }[];
}) {
  const compare = useCompareVersions();
  const [versionA, setVersionA] = useState(versions[1]?.id ?? versions[0]?.id ?? "");
  const [versionB, setVersionB] = useState(versions[0]?.id ?? "");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const variables = Array.from(new Set(versions.flatMap((version) => version.variables ?? [])));

  return (
    <Panel>
      <PanelHeader
        title="A/B two versions"
        subtitle="same input, side by side, with the delta that matters"
        actions={
          <Button
            variant="primary"
            disabled={compare.isPending || !versionA || !versionB}
            onClick={() => compare.mutate({ id: promptId, inputs, versionA, versionB })}
          >
            {compare.isPending ? "Comparing…" : "Compare"}
          </Button>
        }
      />
      <div className="grid gap-2 px-3 pb-3 sm:grid-cols-3">
        <Field label="Version A">
          <Select value={versionA} onChange={(event) => setVersionA(event.target.value)}>
            {versions.map((version) => (
              <option key={version.id} value={version.id}>
                v{version.version}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Version B">
          <Select value={versionB} onChange={(event) => setVersionB(event.target.value)}>
            {versions.map((version) => (
              <option key={version.id} value={version.id}>
                v{version.version}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Input">
          <Input
            value={variables[0] ? inputs[variables[0]] ?? "" : ""}
            onChange={(event) => setInputs({ [variables[0] ?? "input"]: event.target.value })}
            placeholder={variables[0] ? `value for {{${variables[0]}}}` : "input"}
          />
        </Field>
      </div>
      {compare.data ? (
        <div className="grid gap-2 border-t border-[var(--color-line)] p-3 md:grid-cols-2">
          {(["a", "b"] as const).map((side) => {
            const run = compare.data![side];
            return (
              <div key={side} className="rounded-[6px] border border-[var(--color-line)] p-2">
                <div className="mb-1 flex items-center gap-2 text-[11px]">
                  <Badge tone="signal">{side.toUpperCase()} v{run.version}</Badge>
                  <span className="num text-[var(--color-ink-2)]">{ms(run.latency_ms)}</span>
                  <span className="num text-[var(--color-ink-2)]">{usd(run.cost_usd)}</span>
                </div>
                <pre className="max-h-[220px] overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] text-[var(--color-ink-2)]">
                  {run.output}
                </pre>
              </div>
            );
          })}
          <div className="md:col-span-2 flex flex-wrap items-center gap-3 rounded-[6px] border border-[var(--color-line)] px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-2)]">
            <span>cost Δ {usd(compare.data.delta.cost_usd)}</span>
            <span>latency Δ {ms(compare.data.delta.latency_ms)}</span>
            <span>tokens Δ {num(compare.data.delta.output_tokens)}</span>
            {compare.data.identical ? <Badge tone="warn">identical output</Badge> : <Badge tone="ok">outputs differ</Badge>}
          </div>
        </div>
      ) : null}
    </Panel>
  );
}
