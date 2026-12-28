import { useCallback, useState } from "react";
import { api } from "./api";
import { errorMessage } from "./feeds";

export const NO_PASSWORD_KEY_MESSAGE = "Set the admin password before viewing the encryption key.";

// The key lives only in this hook's state, so it is gone when the component using it unmounts.
export function useEncryptionKey() {
  const [key, setKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setError(null);
    setLoading(true);
    api<{ key: string }>("/api/v1/setup/encryption-key")
      .then((r) => setKey(r.key))
      .catch((e) => setError(errorMessage(e, "Could not load the encryption key.")))
      .finally(() => setLoading(false));
  }, []);

  return { key, error, loading, load, hide: () => setKey(null) };
}
