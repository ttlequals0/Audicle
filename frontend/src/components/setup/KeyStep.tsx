import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { SECRET_ENCRYPTION_DOCS_URL, SECRET_ENCRYPTION_LOST_KEY_DOCS_URL } from "../../lib/docs";
import { NO_PASSWORD_KEY_MESSAGE, useEncryptionKey } from "../../lib/encryptionKey";
import { errorMessage } from "../../lib/feeds";
import { SETUP_STATE_KEY } from "../../lib/setup";
import EncryptionKeyDisplay from "../EncryptionKeyDisplay";

export default function KeyStep({
  passwordSet,
  isMacApp,
  onNext,
  onRetry,
  onGoToPassword,
}: {
  passwordSet: boolean;
  isMacApp: boolean;
  onNext: () => void;
  onRetry: () => void;
  onGoToPassword: () => void;
}) {
  const qc = useQueryClient();
  const { key, error: loadError, loading, load } = useEncryptionKey();
  const [saved, setSaved] = useState(false);
  // The server refuses the key until a password is set, so do not ask.
  useEffect(() => {
    if (passwordSet) load();
  }, [passwordSet, load]);
  const keyError = passwordSet ? loadError : NO_PASSWORD_KEY_MESSAGE;

  const ack = useMutation({
    mutationFn: () => api("/api/v1/setup/encryption-key/acknowledge", { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
      onNext();
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (saved && key) ack.mutate();
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="text-sm text-mute">
        Audicle uses this key to encrypt the API keys, cookie jars and Culvert address it saves.{" "}
        {isMacApp ? "A copy is kept in your Audicle data folder." : (
          <>
            A copy is kept in your data folder as <code className="font-mono">.encryption_key</code>.
          </>
        )}
      </p>
      <p className="text-sm text-mute">
        If you lose the key, you must enter the saved secrets again.{" "}
        <a href={SECRET_ENCRYPTION_LOST_KEY_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
          What this means
        </a>
        . To manage the key yourself, set <code className="font-mono">AUDICLE_MASTER_PASSPHRASE</code> instead.{" "}
        <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
          How to set it up
        </a>
      </p>
      {key && <EncryptionKeyDisplay keyText={key} />}
      {loading && (
        <p role="status" className="text-sm text-mute">
          Loading the encryption key...
        </p>
      )}
      {keyError && (
        <p role="alert" className="text-sm text-danger">
          {keyError}
        </p>
      )}
      {passwordSet && (
        <>
          <label className="flex items-center gap-2 text-sm min-h-[44px]">
            <input type="checkbox" checked={saved} disabled={!key || ack.isPending} onChange={(e) => setSaved(e.target.checked)} />
            I saved this key
          </label>
          {ack.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorMessage(ack.error, "Could not save your confirmation. Try again.")}
            </p>
          )}
        </>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {passwordSet ? (
          <button type="submit" className="btn-primary" disabled={!saved || !key || ack.isPending}>
            {ack.isPending ? "Saving..." : "Continue"}
          </button>
        ) : (
          <button type="button" className="btn-primary" onClick={onGoToPassword}>
            Go to Admin password
          </button>
        )}
        {keyError && (
          <button type="button" className="btn-ghost" onClick={passwordSet ? load : onRetry}>
            Try again
          </button>
        )}
        {/* Moves on without acknowledging, so the Settings reminder stays. */}
        <button type="button" className="btn-ghost" onClick={onNext}>
          Skip for now
        </button>
      </div>
      <p className="text-sm text-mute">Settings will keep a reminder until you confirm the key.</p>
    </form>
  );
}
