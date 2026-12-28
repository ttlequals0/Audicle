import { useCallback } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { errorMessage, SETTINGS_KEY } from "./feeds";
import { SETUP_STATE_KEY } from "./setup";

export const NO_PASSWORD_KEY_MESSAGE = "Set the admin password before viewing the encryption key.";

// A mutation, not a query: its data stays in the observer, and gcTime 0 drops it from the cache once it settles.
// reset() detaches the observer, so a response that lands after Hide is not shown.
export function useEncryptionKey() {
  const m = useMutation({
    mutationFn: () => api<{ key: string }>("/api/v1/setup/encryption-key"),
    gcTime: 0,
  });
  const { mutate, reset } = m;
  const load = useCallback(() => mutate(), [mutate]);
  return {
    key: m.data?.key ?? null,
    error: m.error ? errorMessage(m.error, "Could not load the encryption key.") : null,
    loading: m.isPending,
    load,
    hide: reset,
  };
}

// Records that the operator saved the key, then refreshes the setup state and settings that drive the reminders.
export function useAcknowledgeKey(onSuccess?: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api("/api/v1/setup/encryption-key/acknowledge", { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
      qc.invalidateQueries({ queryKey: SETTINGS_KEY });
      onSuccess?.();
    },
  });
}
