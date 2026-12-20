/** Datasets and experiments: run a dataset through a model, then compare two runs honestly. */
import { useEffect, useState } from "react";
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
  Textarea,
  useToast,
} from "../components/ui";
import {
  useAddDatasetItem,
  useCompareExperiments,
  useCreateDataset,
  useDatasetItems,
  useDatasets,
  useExperiments,
  usePromptVersions,
  useRunExperiment,
} from "../lib/queries";
import { ago, pct } from "../lib/format";

function preview(value: unknown, max = 90): string {
  const text = typeof value === "string" ? value : JSON.stringify(value);
  if (!text) return "—";
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

export function DatasetsPage() {
  const datasets = useDatasets();
  const [selected, setSelected] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [itemOpen, setItemOpen] = useState(false);
  const [runOpen, setRunOpen] = useState(false);
  const [name, setName] = useState("");
  const [itemInput, setItemInput] = useState('{"text": "My invoice does not match the receipt"}');
  const [itemExpected, setItemExpected] = useState("");
  const [model, setModel] = useState("");
  const [promptVersionId, setPromptVersionId] = useState("");
  const [limit, setLimit] = useState("25");
  const [compareA, setCompareA] = useState("");
  const [compareB, setCompareB] = useState("");

  const create = useCreateDataset();
  const addItem = useAddDatasetItem();
  const runExperiment = useRunExperiment();
  const compare = useCompareExperiments();
  const versions = usePromptVersions();
  const { push } = useToast();

  const items = datasets.data?.items ?? [];
  useEffect(() => {
    if (!selected && items.length) setSelected(items[0].id);
  }, [items, selected]);

  const datasetItems = useDatasetItems(selected);
  const experiments = useExperiments(selected ?? undefined);
  const promptVersions = versions.data?.items ?? [];

  return (
    <Screen>
      <CompactHeader
        title="Datasets"
        subtitle="a dataset is a regression suite for a prompt or a model"
        actions={<Button variant="primary" onClick={() => setCreateOpen(true)}>New dataset</Button>}
      />

      <div className="grid gap-2 lg:grid-cols-[280px_minmax(0,1fr)]">
        <Panel className="overflow-hidden">
          <PanelHeader title="Datasets" subtitle={`${items.length} total`} />
          {datasets.isLoading ? (
            <div className="p-2">
              <Skeleton className="h-20 w-full" />
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              title="No datasets yet"
              hint="Add a few input/expected pairs, run them against two models, and compare with a significance test."
              action={<Button variant="primary" onClick={() => setCreateOpen(true)}>Create one</Button>}
            />
          ) : (
            <ul className="max-h-[calc(100vh-220px)] overflow-auto">
              {items.map((dataset) => (
                <li key={dataset.id}>
                  <button
                    onClick={() => setSelected(dataset.id)}
                    aria-pressed={selected === dataset.id}
                    className={`w-full border-b border-[var(--color-line)] px-3 py-2 text-left transition-colors ${
                      selected === dataset.id
                        ? "bg-[var(--color-signal-soft)] shadow-[inset_2px_0_0_var(--color-signal)]"
                        : "hover:bg-[var(--color-surface-2)]"
                    }`}
                  >
                    <div className="truncate text-[12.5px]">{dataset.name}</div>
                    <div className="mt-0.5 flex items-center gap-2 font-mono text-[10px] text-[var(--color-ink-3)]">
                      <span>{dataset.item_count} items</span>
                      <span>·</span>
                      <span>{dataset.experiment_count} runs</span>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>

        <div className="min-w-0">
          {!selected ? (
            <Panel>
              <EmptyState title="Select a dataset" hint="Items and experiment runs appear here." />
            </Panel>
          ) : datasetItems.isError ? (
            <ErrorState error={datasetItems.error as Error} onRetry={() => datasetItems.refetch()} />
          ) : (
            <>
              <Panel className="mb-2 overflow-hidden">
                <PanelHeader
                  title="Items"
                  subtitle={`${datasetItems.data?.items.length ?? 0} rows`}
                  actions={
                    <>
                      <Button onClick={() => setItemOpen(true)}>Add item</Button>
                      <Button variant="primary" onClick={() => setRunOpen(true)}>Run experiment</Button>
                    </>
                  }
                />
                {datasetItems.isLoading ? (
                  <div className="p-2">
                    <Skeleton className="h-24 w-full" />
                  </div>
                ) : datasetItems.data?.items.length ? (
                  <table className="w-full">
                    <thead>
                      <tr className="label">
                        <th className="px-3 py-1.5 text-left">input</th>
                        <th className="px-3 py-1.5 text-left">expected</th>
                        <th className="px-3 py-1.5 text-right">added</th>
                      </tr>
                    </thead>
                    <tbody>
                      {datasetItems.data.items.map((item) => (
                        <tr key={item.id} className="border-t border-[var(--color-line)]">
                          <td className="max-w-[420px] truncate px-3 py-1.5 font-mono text-[11px]">{preview(item.input)}</td>
                          <td className="max-w-[240px] truncate px-3 py-1.5 font-mono text-[11px] text-[var(--color-ink-2)]">
                            {item.expected === null || item.expected === undefined ? "—" : preview(item.expected)}
                          </td>
                          <td className="num px-3 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">
                            {ago(item.created_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <EmptyState
                    title="No items"
                    hint="An item is one input (and optionally the expected output) used by every experiment run."
                    action={<Button variant="primary" onClick={() => setItemOpen(true)}>Add the first item</Button>}
                  />
                )}
              </Panel>

              <Panel className="overflow-hidden">
                <PanelHeader
                  title="Experiments"
                  subtitle="each run is the whole dataset through one model"
                  actions={
                    <Button
                      disabled={!compareA || !compareB || compare.isPending}
                      onClick={() => compare.mutate({ a: compareA, b: compareB })}
                    >
                      Compare A/B
                    </Button>
                  }
                />
                {experiments.data?.items.length ? (
                  <table className="w-full">
                    <thead>
                      <tr className="label">
                        <th className="px-3 py-1.5 text-left">compare</th>
                        <th className="px-3 py-1.5 text-left">model</th>
                        <th className="px-3 py-1.5 text-right">items</th>
                        <th className="px-3 py-1.5 text-right">mean score</th>
                        <th className="px-3 py-1.5 text-left">provider</th>
                        <th className="px-3 py-1.5 text-right">when</th>
                      </tr>
                    </thead>
                    <tbody>
                      {experiments.data.items.map((experiment) => {
                        const summary = experiment.summary ?? {};
                        return (
                          <tr key={experiment.id} className="border-t border-[var(--color-line)]">
                            <td className="px-3 py-1.5">
                              <span className="flex gap-1">
                                {(["A", "B"] as const).map((slot) => {
                                  const value = slot === "A" ? compareA : compareB;
                                  const active = value === experiment.id;
                                  return (
                                    <button
                                      key={slot}
                                      onClick={() => (slot === "A" ? setCompareA(experiment.id) : setCompareB(experiment.id))}
                                      aria-pressed={active}
                                      className={`rounded-[3px] border px-1.5 py-0.5 font-mono text-[10px] ${
                                        active
                                          ? "border-[var(--color-signal)] bg-[var(--color-signal-soft)] text-[var(--color-ink)]"
                                          : "border-[var(--color-line-strong)] text-[var(--color-ink-3)]"
                                      }`}
                                    >
                                      {slot}
                                    </button>
                                  );
                                })}
                              </span>
                            </td>
                            <td className="px-3 py-1.5 font-mono text-[11px]">{experiment.model || "default"}</td>
                            <td className="num px-3 py-1.5 text-right text-[11.5px]">{String(summary.items ?? "—")}</td>
                            <td className="num px-3 py-1.5 text-right text-[11.5px]">
                              {typeof summary.mean_score === "number" ? pct(Number(summary.mean_score) * 100, 1) : "—"}
                            </td>
                            <td className="px-3 py-1.5">
                              <Badge tone={summary.mocked ? "warn" : "ok"}>{String(summary.provider ?? "—")}</Badge>
                            </td>
                            <td className="num px-3 py-1.5 text-right text-[10.5px] text-[var(--color-ink-3)]">
                              {ago(experiment.started_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                ) : (
                  <EmptyState title="No runs yet" hint="Run the dataset to create the first experiment." />
                )}

                {compare.data ? (
                  <div className="border-t border-[var(--color-line)] px-3 py-2">
                    <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
                      <Badge tone={compare.data.verdict === "distinguishable" ? "ok" : "warn"}>
                        {compare.data.verdict}
                      </Badge>
                      <span className="text-[var(--color-ink-2)]">
                        mean Δ {compare.data.stats.mean_diff?.toFixed(3)} · 95% CI [
                        {compare.data.stats.ci_low?.toFixed(3)}, {compare.data.stats.ci_high?.toFixed(3)}] · p=
                        {compare.data.stats.p_two_sided?.toFixed(3)}
                      </span>
                      <span className="text-[var(--color-ink-3)]">paired on {compare.data.paired_items} items</span>
                    </div>
                    <p className="mt-1 text-[10.5px] leading-relaxed text-[var(--color-ink-3)]">
                      A paired bootstrap, not a vibe check: if the interval straddles zero the difference is not
                      distinguishable from noise, and the verdict says so.
                    </p>
                  </div>
                ) : null}
              </Panel>
            </>
          )}
        </div>
      </div>

      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New dataset"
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
              }}
            >
              Create
            </Button>
          </>
        }
      >
        <Field label="Name" hint="e.g. support-refunds — the behaviour you do not want to regress">
          <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="support-refunds" />
        </Field>
      </Dialog>

      <Dialog
        open={itemOpen}
        onClose={() => setItemOpen(false)}
        title="Add dataset item"
        width={600}
        footer={
          <>
            <Button onClick={() => setItemOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={addItem.isPending}
              onClick={async () => {
                if (!selected) return;
                let parsed: unknown = itemInput;
                try {
                  parsed = JSON.parse(itemInput);
                } catch {
                  /* accept plain text too */
                }
                let expected: unknown = itemExpected || undefined;
                if (itemExpected) {
                  try {
                    expected = JSON.parse(itemExpected);
                  } catch {
                    /* plain text */
                  }
                }
                await addItem.mutateAsync({ id: selected, input: parsed, expected });
                setItemOpen(false);
                datasetItems.refetch();
                datasets.refetch();
                push({ title: "Item added", tone: "ok" });
              }}
            >
              Add item
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2">
          <Field label="Input" hint="JSON or plain text — this is what the model receives">
            <Textarea rows={4} value={itemInput} onChange={(event) => setItemInput(event.target.value)} />
          </Field>
          <Field label="Expected (optional)" hint="A substring the response should contain, or JSON">
            <Textarea rows={2} value={itemExpected} onChange={(event) => setItemExpected(event.target.value)} />
          </Field>
        </div>
      </Dialog>

      <Dialog
        open={runOpen}
        onClose={() => setRunOpen(false)}
        title="Run experiment"
        width={560}
        footer={
          <>
            <Button onClick={() => setRunOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              disabled={runExperiment.isPending}
              onClick={async () => {
                if (!selected) return;
                const result = await runExperiment.mutateAsync({
                  id: selected,
                  model: model || undefined,
                  promptVersionId: promptVersionId || undefined,
                  limit: Number(limit) || 25,
                });
                setRunOpen(false);
                experiments.refetch();
                datasets.refetch();
                push({
                  title: "Experiment finished",
                  tone: "ok",
                  detail: `mean score ${String(result.summary.mean_score ?? "—")} · ${String(result.summary.provider ?? "")}`,
                });
              }}
            >
              {runExperiment.isPending ? "Running…" : "Run"}
            </Button>
          </>
        }
      >
        <div className="flex flex-col gap-2">
          <Field label="Model" hint="blank uses the project provider and its default model">
            <Input value={model} onChange={(event) => setModel(event.target.value)} placeholder="llama-3.1-8b-instant" />
          </Field>
          <Field label="Prompt version (optional)" hint="run a prompt version over the dataset instead of a bare prompt">
            <Select value={promptVersionId} onChange={(event) => setPromptVersionId(event.target.value)}>
              <option value="">none — send the input directly</option>
              {promptVersions.map((version) => (
                <option key={version.id} value={version.id}>
                  {version.prompt_name} v{version.version}
                  {version.label ? ` · ${version.label}` : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Item limit">
            <Input value={limit} onChange={(event) => setLimit(event.target.value)} />
          </Field>
        </div>
      </Dialog>
    </Screen>
  );
}
