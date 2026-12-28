import { useContext, useEffect } from "react";
import { SECRET_ENCRYPTION_DOCS_URL } from "../lib/docs";
import { useAcknowledgeKey, useEncryptionKey } from "../lib/encryptionKey";
import type { SecretEncryption } from "../lib/api";
import { WARNING_TONE } from "../lib/tones";
import EncryptionKeyDisplay from "./EncryptionKeyDisplay";
import SavedKeyTick from "./SavedKeyTick";
import { SectionVisibleContext } from "./SectionVisibleContext";
import StatusMessage from "./StatusMessage";

// Shows a generated key on request; cleared on Hide, section collapse, category change, tab hidden and unmount.
export default function EncryptionKeyReveal({
  encryption,
  passwordSet,
  isMacApp,
}: {
  encryption: SecretEncryption | undefined;
  passwordSet: boolean;
  isMacApp: boolean;
}) {
  const { key, error, loading, load, hide } = useEncryptionKey();
  const ack = useAcknowledgeKey();
  const sectionVisible = useContext(SectionVisibleContext);
  useEffect(() => {
    if (!sectionVisible) hide();
  }, [sectionVisible, hide]);
  useEffect(() => {
    const onChange = () => {
      if (document.visibilityState === "hidden") hide();
    };
    document.addEventListener("visibilitychange", onChange);
    return () => document.removeEventListener("visibilitychange", onChange);
  }, [hide]);
  if (!passwordSet || encryption?.key_source !== "generated") return null;
  return (
    <section className="space-y-3 pt-3 border-t border-line" aria-label="Encryption key">
      <p className="text-sm text-mute">
        Audicle generated this key and keeps a copy in the data folder
        {isMacApp ? "" : <> as <code className="font-mono">.encryption_key</code></>}. It encrypts the API keys,
        cookie jars and Culvert address Audicle saves. Anyone signed in as admin can show it.{" "}
        <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
          Secret encryption
        </a>
      </p>
      {!encryption.key_acknowledged && (
        <div className={`rounded-md border p-3 text-sm ${WARNING_TONE}`} role="status">
          You have not confirmed that you saved this key. Show it and store a copy somewhere safe.
        </div>
      )}
      {key ? (
        <>
          <EncryptionKeyDisplay keyText={key} />
          {!encryption.key_acknowledged && (
            <SavedKeyTick
              checked={ack.isPending || ack.isSuccess}
              disabled={ack.isPending}
              onChange={(checked) => checked && ack.mutate()}
              error={ack.error}
            />
          )}
          <button type="button" className="btn-ghost" onClick={hide}>
            Hide encryption key
          </button>
        </>
      ) : (
        <button type="button" className="btn-ghost" disabled={loading} onClick={load}>
          {loading ? "Loading..." : "Show encryption key"}
        </button>
      )}
      <StatusMessage as="p" msg={error ? { ok: false, text: error } : null} />
    </section>
  );
}
