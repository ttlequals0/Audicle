import { useState } from "react";
import { useQueryClient, type QueryKey } from "@tanstack/react-query";

export type RefreshResult = { ok: true } | { ok: false; error: unknown };

// A live fetch that replaces a query's cached data; cancels any in-flight refetch first.
export function useForcedRefresh<T>(queryKey: QueryKey, fetcher: () => Promise<T>) {
  const qc = useQueryClient();
  const [checking, setChecking] = useState(false);
  const check = async (): Promise<RefreshResult> => {
    setChecking(true);
    try {
      await qc.cancelQueries({ queryKey });
      qc.setQueryData(queryKey, await fetcher());
      return { ok: true };
    } catch (error) {
      return { ok: false, error };
    } finally {
      setChecking(false);
    }
  };
  return { checking, check };
}
