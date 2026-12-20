/** Query hooks. One place maps screen needs onto API calls and cache keys. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Filters } from "./api";

export const qk = {
  summary: (f: Filters) => ["summary", f] as const,
  timeseries: (f: Filters) => ["timeseries", f] as const,
  breakdown: (f: Filters) => ["breakdown", f] as const,
  pareto: (f: Filters) => ["pareto", f] as const,
  spans: (f: Filters) => ["spans", f] as const,
  traces: (f: Filters) => ["traces", f] as const,
  trace: (id: string) => ["trace", id] as const,
  span: (id: string) => ["span", id] as const,
  payload: (id: string) => ["payload", id] as const,
  spanScores: (id: string) => ["span-scores", id] as const,
  facets: (hours: number) => ["facets", hours] as const,
  evaluators: ["evaluators"] as const,
  scores: (f: Filters) => ["scores", f] as const,
  rules: ["alert-rules"] as const,
  events: (f: Filters) => ["alert-events", f] as const,
  prices: ["prices"] as const,
  prompts: ["prompts"] as const,
  prompt: (id: string) => ["prompt", id] as const,
  datasets: ["datasets"] as const,
  datasetItems: (id: string) => ["dataset-items", id] as const,
  experiments: (id?: string) => ["experiments", id ?? "all"] as const,
  channels: ["channels"] as const,
  version: ["version"] as const,
};

const LIVE = { refetchInterval: 15000, staleTime: 5000 } as const;

export const useSummary = (filters: Filters) =>
  useQuery({ queryKey: qk.summary(filters), queryFn: () => api.summary(filters), ...LIVE });

export const useTimeseries = (filters: Filters) =>
  useQuery({ queryKey: qk.timeseries(filters), queryFn: () => api.timeseries(filters), ...LIVE });

export const useBreakdown = (filters: Filters & { by: string }) =>
  useQuery({ queryKey: qk.breakdown(filters), queryFn: () => api.breakdown(filters), ...LIVE });

export const usePareto = (filters: Filters) =>
  useQuery({ queryKey: qk.pareto(filters), queryFn: () => api.costPareto(filters), ...LIVE });

export const useSpans = (filters: Filters) =>
  useQuery({ queryKey: qk.spans(filters), queryFn: () => api.spans(filters), ...LIVE });

export const useTraces = (filters: Filters) =>
  useQuery({ queryKey: qk.traces(filters), queryFn: () => api.traces(filters), ...LIVE });

export const useTrace = (id: string) =>
  useQuery({ queryKey: qk.trace(id), queryFn: () => api.trace(id), enabled: Boolean(id) });

export const useSpan = (id: string) =>
  useQuery({ queryKey: qk.span(id), queryFn: () => api.span(id), enabled: Boolean(id) });

export const usePayload = (id: string | null) =>
  useQuery({
    queryKey: qk.payload(id ?? ""),
    queryFn: () => api.spanPayload(id as string),
    enabled: Boolean(id),
    retry: false,
  });

export const useSpanScores = (id: string | null) =>
  useQuery({
    queryKey: qk.spanScores(id ?? ""),
    queryFn: () => api.spanScores(id as string),
    enabled: Boolean(id),
  });

export const useSemanticSearch = () =>
  useMutation({ mutationFn: (input: { query: string; limit?: number }) => api.semanticSearch(input) });

export const useEmbeddingsStatus = () =>
  useQuery({ queryKey: ["embeddings-status"], queryFn: () => api.embeddingsStatus(), staleTime: 60000 });

export const useFacets = (hours: number) =>
  useQuery({ queryKey: qk.facets(hours), queryFn: () => api.facets(hours), staleTime: 30000 });

export const useEvaluators = () =>
  useQuery({ queryKey: qk.evaluators, queryFn: () => api.evaluators(), ...LIVE });

export const useScores = (filters: Filters) =>
  useQuery({ queryKey: qk.scores(filters), queryFn: () => api.scores(filters) });

export const useRules = () =>
  useQuery({ queryKey: qk.rules, queryFn: () => api.alertRules(), ...LIVE });

export const useEvents = (filters: Filters) =>
  useQuery({ queryKey: qk.events(filters), queryFn: () => api.alertEvents(filters), ...LIVE });

export const usePrompts = () =>
  useQuery({ queryKey: qk.prompts, queryFn: () => api.prompts() });

export const usePrompt = (id: string | null) =>
  useQuery({ queryKey: qk.prompt(id ?? ""), queryFn: () => api.prompt(id as string), enabled: Boolean(id) });

export const usePromptVersions = () =>
  useQuery({
    queryKey: ["prompt-versions"],
    queryFn: () => api.promptVersions(),
    staleTime: 15000,
  });

export const useDatasets = () => useQuery({ queryKey: qk.datasets, queryFn: () => api.datasets() });

export const useDatasetItems = (id: string | null) =>
  useQuery({
    queryKey: qk.datasetItems(id ?? ""),
    queryFn: () => api.datasetItems(id as string),
    enabled: Boolean(id),
  });

export const useExperiments = (datasetId?: string) =>
  useQuery({ queryKey: qk.experiments(datasetId), queryFn: () => api.experiments(datasetId) });

export const useChannels = () => useQuery({ queryKey: qk.channels, queryFn: () => api.channels() });

export const usePrices = () => useQuery({ queryKey: qk.prices, queryFn: () => api.prices(), staleTime: 300000 });

export const useVersion = () => useQuery({ queryKey: qk.version, queryFn: () => api.version(), staleTime: 60000 });

export function useInvalidateAll() {
  const client = useQueryClient();
  return () => client.invalidateQueries();
}

export function useDemo() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (traces: number) => api.demo(traces), onSuccess: invalidate });
}

export function useRunEvaluator() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (id: string) => api.runEvaluator(id), onSuccess: invalidate });
}

export function useCreateEvaluator() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => api.createEvaluator(body),
    onSuccess: invalidate,
  });
}

export function useCreateRule() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => api.createRule(body),
    onSuccess: invalidate,
  });
}

export function useDeleteRule() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (id: string) => api.deleteRule(id), onSuccess: invalidate });
}

export function useEvaluateAlerts() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: () => api.evaluateAlerts(), onSuccess: invalidate });
}

export function useCreatePrompt() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (body: { name: string; description?: string }) => api.createPrompt(body),
    onSuccess: invalidate,
  });
}

export function useAddVersion() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (input: { id: string; body: Parameters<typeof api.addVersion>[1] }) =>
      api.addVersion(input.id, input.body),
    onSuccess: invalidate,
  });
}

export function useSetLabel() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (input: { id: string; label: string; versionId: string }) =>
      api.setLabel(input.id, { label: input.label, version_id: input.versionId }),
    onSuccess: invalidate,
  });
}

export function useRunPrompt() {
  return useMutation({
    mutationFn: (input: { id: string; inputs: Record<string, string>; model?: string; versionId?: string }) =>
      api.runPrompt(input.id, { inputs: input.inputs, model: input.model, version_id: input.versionId }),
  });
}

export function useCompareVersions() {
  return useMutation({
    mutationFn: (input: { id: string; inputs: Record<string, string>; versionA?: string; versionB?: string }) =>
      api.compareVersions(input.id, {
        inputs: input.inputs,
        version_a: input.versionA,
        version_b: input.versionB,
      }),
  });
}

export function useCreateDataset() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (body: { name: string; description?: string }) => api.createDataset(body),
    onSuccess: invalidate,
  });
}

export function useAddDatasetItem() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (input: { id: string; input: unknown; expected?: unknown }) =>
      api.addDatasetItem(input.id, { input: input.input, expected: input.expected }),
    onSuccess: invalidate,
  });
}

export function useRunExperiment() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (input: { id: string; model?: string; promptVersionId?: string; limit?: number }) =>
      api.runExperiment(input.id, {
        model: input.model,
        prompt_version_id: input.promptVersionId,
        limit: input.limit,
      }),
    onSuccess: invalidate,
  });
}

export function useCompareExperiments() {
  return useMutation({
    mutationFn: (input: { a: string; b: string }) => api.compareExperiments(input.a, input.b),
  });
}

export function useCreateChannel() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: (body: { kind: string; name: string; config: Record<string, unknown> }) =>
      api.createChannel(body),
    onSuccess: invalidate,
  });
}

export function useTestChannel() {
  return useMutation({ mutationFn: (id: string) => api.testChannel(id) });
}

export function useDeleteChannel() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (id: string) => api.deleteChannel(id), onSuccess: invalidate });
}

export function useResolveEvent() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (id: number) => api.resolveEvent(id), onSuccess: invalidate });
}
