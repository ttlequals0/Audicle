import type { Ref } from "react";
import { useCopy } from "../lib/useCopy";
import StatusMessage from "./StatusMessage";

// The key in a read-only monospace box that wraps on a narrow screen, with a copy button.
export default function EncryptionKeyDisplay({ keyText, fieldRef }: { keyText: string; fieldRef?: Ref<HTMLDivElement> }) {
  const { copied, failed, copy } = useCopy();
  return (
    <div className="space-y-1">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
        <div
          ref={fieldRef}
          role="textbox"
          aria-readonly="true"
          aria-label="Encryption key"
          tabIndex={0}
          className="field flex items-center min-h-11 flex-1 min-w-0 font-mono text-xs break-all select-all"
        >
          {keyText}
        </div>
        <button type="button" className="btn-ghost shrink-0 justify-center" onClick={() => copy(keyText)}>
          {copied ? "Copied" : "Copy key"}
        </button>
      </div>
      <span role="status" className="sr-only">
        {copied ? "Key copied" : ""}
      </span>
      <StatusMessage as="p" msg={failed ? { ok: false, text: "Could not copy the key." } : null} />
    </div>
  );
}
