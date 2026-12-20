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

export function useResolveEvent() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: (id: number) => api.resolveEvent(id), onSuccess: invalidate });
}
