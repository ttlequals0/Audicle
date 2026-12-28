import { errorMessage } from "../lib/feeds";
import StatusMessage from "./StatusMessage";

// The "I saved this key" tick with the text shown when recording it fails.
export default function SavedKeyTick({
  checked,
  disabled,
  onChange,
  error,
}: {
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
  error: unknown;
}) {
  return (
    <>
      <label className="flex items-center gap-2 text-sm min-h-[44px]">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
        I saved this key
      </label>
      <StatusMessage
        as="p"
        msg={error ? { ok: false, text: errorMessage(error, "Could not save your confirmation. Try again.") } : null}
      />
    </>
  );
}
