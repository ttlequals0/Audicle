import { useContext, useEffect, useRef } from "react";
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
  const fieldRef = useRef<HTMLDivElement>(null);
  const showRef = useRef<HTMLButtonElement>(null);
  const hideRef = useRef<HTMLButtonElement>(null);
  // Set by the buttons only, so a key cleared by collapse, search or a hidden tab never takes focus.
  const focusNext = useRef<"field" | "show" | null>(null);
  useEffect(() => {
    if (focusNext.current === "field" && key) fieldRef.current?.focus();
    else if (focusNext.current === "show" && !key) showRef.current?.focus();
    else return;
    focusNext.current = null;
  }, [key]);
  // The confirmed status replaces the tick that had focus; a hidden key has no Hide button to take it.
  useEffect(() => {
    if (ack.isSuccess) hideRef.current?.focus();
  }, [ack.isSuccess]);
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
        cookie jars, and Culvert address Audicle saves. Anyone signed in as admin can show it.{" "}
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
          <EncryptionKeyDisplay keyText={key} fieldRef={fieldRef} />
          {ack.isSuccess ? (
            <p role="status" className="text-sm text-accent">
              Key confirmed.
            </p>
          ) : !encryption.key_acknowledged && (
            <SavedKeyTick
              checked={ack.isPending}
              disabled={ack.isPending}
              onChange={(checked) => checked && ack.mutate()}
              error={ack.error}
            />
          )}
          <button
            ref={hideRef}
            type="button"
            className="btn-ghost"
            onClick={() => {
              focusNext.current = "show";
              hide();
            }}
          >
            Hide encryption key
          </button>
        </>
      ) : (
        <button
          ref={showRef}
          type="button"
          className="btn-ghost"
          disabled={loading}
          onClick={() => {
            focusNext.current = "field";
            load();
          }}
        >
          {loading ? "Loading..." : "Show encryption key"}
        </button>
      )}
      <StatusMessage as="p" msg={error ? { ok: false, text: error } : null} />
    </section>
  );
}
