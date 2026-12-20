/** Evaluations: deterministic checkers and sampled LLM judges, plus the review inbox. */
import { useState } from "react";
import { CompactHeader, Screen } from "../components/Screen";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  Input,
  Panel,
  PanelHeader,
  Select,
  Skeleton,
  Tabs,
  Textarea,
  useToast,
} from "../components/ui";
import { useCreateEvaluator, useEvaluators, useRunEvaluator, useScores } from "../lib/queries";
import { ago, num, pct } from "../lib/format";

export function EvaluationsPage() {
  const evaluators = useEvaluators();
  const scores = useScores({ limit: 50 });
  const create = useCreateEvaluator();
  const run = useRunEvaluator();
  const { push } = useToast();
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"evaluators" | "scores">("evaluators");
  const [name, setName] = useState("latency-budget");
  const [kind, setKind] = useState<"deterministic" | "llm_judge">("deterministic");
  const [checker, setChecker] = useState("max_latency");
  const [threshold, setThreshold] = useState("2000");
  const [rubric, setRubric] = useState("The reply must be specific, actionable and free of invented policy.");
  const [sampling, setSampling] = useState("100");

  const submit = async () => {
    const samplingBp = Math.round(Math.min(100, Math.max(0, Number(sampling))) * 100);
    const config =
      kind === "deterministic" ? { checker, value: Number(threshold) } : { rubric };
    await create.mutateAsync({ name, kind, config, sampling_bp: samplingBp, enabled: true });
    push({ title: "Evaluator saved", tone: "ok", detail: `${name} · ${pct(samplingBp / 100, 0)} sampling` });
    setOpen(false);
  };

  return (
    <Screen>
      <CompactHeader
        title="Evaluations"
        subtitle="deterministic checkers are free · judges are sampled and their own calls are traced"
        actions={<Button variant="primary" onClick={() => setOpen(true)}>New evaluator</Button>}
      />

      <Tabs
        tabs={[
          { id: "evaluators", label: "Evaluators", count: evaluators.data?.items.length },
          { id: "scores", label: "Scores inbox", count: scores.data?.items.length },
        ]}
        value={tab}
        onChange={setTab}
      />

      {tab === "evaluators" ? (
        <Panel className="mt-2 overflow-hidden">
          {evaluators.isLoading ? (
            <div className="p-2">
              <Skeleton className="h-24 w-full" />
            </div>
          ) : evaluators.isError ? (
            <ErrorState error={evaluators.error as Error} onRetry={() => evaluators.refetch()} />
          ) : evaluators.data?.items.length ? (
            <table className="w-full">
              <thead>
                <tr className="label">
                  <th className="px-2 py-1 text-left">name</th>
                  <th className="px-2 py-1 text-left">kind</th>
                  <th className="px-2 py-1 text-left">config</th>
                  <th className="px-2 py-1 text-right">sampling</th>
                  <th className="px-2 py-1 text-right">scores</th>
                  <th className="px-2 py-1 text-right">avg</th>
                  <th className="px-2 py-1" />
                </tr>
              </thead>
              <tbody>
                {evaluators.data.items.map((evaluator) => (
                  <tr key={evaluator.id} className="border-t border-[var(--color-line)]">
                    <td className="px-2 py-1.5 text-[12px]">{evaluator.name}</td>
                    <td className="px-2 py-1.5">
                      <Badge tone={evaluator.kind === "llm_judge" ? "signal" : "neutral"}>{evaluator.kind}</Badge>
                    </td>
                    <td className="max-w-[280px] truncate px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">
                      {JSON.stringify(evaluator.config)}
                    </td>
                    <td className="num px-2 py-1.5 text-right text-[11.5px]">{pct(evaluator.sampling_bp / 100, 2)}</td>
                    <td className="num px-2 py-1.5 text-right text-[11.5px]">{num(evaluator.score_count ?? 0)}</td>
                    <td className="num px-2 py-1.5 text-right text-[11.5px]">
                      {evaluator.avg_value === null || evaluator.avg_value === undefined ? "—" : evaluator.avg_value.toFixed(2)}
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      <Button
                        onClick={async () => {
                          const report = await run.mutateAsync(evaluator.id);
                          push({
                            title: `${report.evaluator}: ${report.judged} judged`,
                            tone: report.failed ? "err" : "ok",
                            detail: `${report.skipped_by_sampling} skipped by sampling · provider ${report.provider}`,
                          });
                        }}
                        disabled={run.isPending}
                      >
                        Run now
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState
              title="No evaluators yet"
              hint="Start with a free deterministic checker like max_latency, then add a sampled LLM judge."
              action={<Button variant="primary" onClick={() => setOpen(true)}>Create the first evaluator</Button>}
            />
          )}
        </Panel>
      ) : (
        <Panel className="mt-2 overflow-hidden">
          {scores.data?.items.length ? (
            <table className="w-full">
              <thead>
                <tr className="label">
                  <th className="px-2 py-1 text-left">evaluator</th>
                  <th className="px-2 py-1 text-left">span</th>
                  <th className="px-2 py-1 text-right">value</th>
                  <th className="px-2 py-1 text-left">label</th>
                  <th className="px-2 py-1 text-left">explanation</th>
                  <th className="px-2 py-1 text-right">when</th>
                </tr>
              </thead>
              <tbody>
                {scores.data.items.map((score) => (
                  <tr key={score.id} className="border-t border-[var(--color-line)]">
                    <td className="px-2 py-1.5 text-[12px]">{score.evaluator}</td>
                    <td className="max-w-[160px] truncate px-2 py-1.5 font-mono text-[10.5px] text-[var(--color-ink-3)]">{score.span_id}</td>
                    <td className="px-2 py-1.5 text-right">
                      <Badge tone={score.value >= 0.5 ? "ok" : "err"}>{score.value.toFixed(2)}</Badge>
                    </td>
                    <td className="px-2 py-1.5 text-[11.5px]">{score.label}</td>
                    <td className="max-w-[420px] truncate px-2 py-1.5 text-[11.5px] text-[var(--color-ink-2)]" title={score.explanation}>
                      {score.explanation}
                    </td>
                    <td className="num px-2 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">{ago(score.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState title="No scores yet" hint="Run an evaluator and its scores land here." />
          )}
        </Panel>
      )}

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="New evaluator"
        footer={
          <>
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" onClick={submit} disabled={create.isPending}>
              {create.isPending ? "Saving…" : "Save evaluator"}
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2.5">
          <Field label="Name">
            <Input value={name} onChange={(event) => setName(event.target.value)} />
          </Field>
          <Field label="Kind">
            <Select value={kind} onChange={(event) => setKind(event.target.value as "deterministic" | "llm_judge")}>
              <option value="deterministic">deterministic (free)</option>
              <option value="llm_judge">LLM judge (sampled)</option>
            </Select>
          </Field>
          {kind === "deterministic" ? (
            <>
              <Field label="Checker">
                <Select value={checker} onChange={(event) => setChecker(event.target.value)}>
                  {(evaluators.data?.checkers ?? ["max_latency"]).map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Threshold">
                <Input value={threshold} onChange={(event) => setThreshold(event.target.value)} />
              </Field>
            </>
          ) : (
            <Field label="Rubric">
              <Textarea rows={4} value={rubric} onChange={(event) => setRubric(event.target.value)} />
            </Field>
          )}
          <Field label="Sampling %" hint="deterministic per span: the same span is always in or out of the sample">
            <Input value={sampling} onChange={(event) => setSampling(event.target.value)} />
          </Field>
        </div>
      </Dialog>
    </Screen>
  );
}
