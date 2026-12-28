import { useCallback, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "./api";
import { errorMessage, SETTINGS_KEY } from "./feeds";
import { SETUP_STATE_KEY } from "./setup";

export const NO_PASSWORD_KEY_MESSAGE = "Set the admin password before viewing the encryption key.";

// The key lives only in this hook's state, so it is gone when the component using it unmounts.
export function useEncryptionKey() {
  const [key, setKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  // Bumped by hide, so a response that arrives after it is dropped.
  const generation = useRef(0);

  const load = useCallback(() => {
    setError(null);
    setLoading(true);
    const mine = ++generation.current;
    api<{ key: string }>("/api/v1/setup/encryption-key")
      .then((r) => {
        if (mine === generation.current) setKey(r.key);
      })
      .catch((e) => setError(errorMessage(e, "Could not load the encryption key.")))
      .finally(() => setLoading(false));
  }, []);

  const hide = useCallback(() => {
    generation.current++;
    setKey(null);
  }, []);

  return { key, error, loading, load, hide };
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
