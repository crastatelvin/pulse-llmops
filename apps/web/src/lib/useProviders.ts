/** Provider + model discovery hooks. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type ProviderInfo } from "./api";

export const providerKeys = {
  list: ["providers"] as const,
  models: (id: string) => ["provider-models", id] as const,
};

export const useProviders = () =>
  useQuery({
    queryKey: providerKeys.list,
    queryFn: () => api.providers(),
    staleTime: 20000,
    refetchInterval: 30000,
  });

export const useProviderModels = (providerId: string | null) =>
  useQuery({
    queryKey: providerKeys.models(providerId ?? ""),
    queryFn: () => api.providerModels(providerId as string),
    enabled: Boolean(providerId),
    staleTime: 60000,
    retry: false,
  });

export function useRefreshProviders() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.refreshProviders(),
    onSuccess: () => client.invalidateQueries({ queryKey: providerKeys.list }),
  });
}

export function useTestProvider() {
  return useMutation({
    mutationFn: (input: { id: string; model: string }) =>
      api.testProvider(input.id, input.model),
  });
}

export function flattenProviders(data?: { items: ProviderInfo[]; active: string | null; configured: boolean }) {
  return data?.items ?? [];
}
