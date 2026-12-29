import { useQuery, type UseQueryOptions } from "@tanstack/react-query";
import { api, SettingsPayload } from "./api";
import { SETTINGS_KEY } from "./feeds";

// 30 s matches the app-wide default, the shortest stale time any caller used.
const SETTINGS_STALE_MS = 30_000;

export function useSettings(
  options: Omit<UseQueryOptions<SettingsPayload>, "queryKey" | "queryFn"> = {}
) {
  return useQuery({
    queryKey: SETTINGS_KEY,
    queryFn: () => api<SettingsPayload>("/api/v1/settings"),
    staleTime: SETTINGS_STALE_MS,
    ...options,
  });
}
