// A read-only value with a copy-to-clipboard button. Selects on focus so the
// keyboard path works when the clipboard API is blocked (non-HTTPS origin).
export default function CopyRow({
  label,
  value,
  copied,
  onCopy,
}: {
  label: string;
  value: string;
  copied: boolean;
  onCopy: () => void;
}) {
  return (
    <div className="space-y-1">
      <label className="label">{label}</label>
      <div className="flex items-center gap-2">
        <input
          className="field flex-1 min-h-11 font-mono text-xs"
          aria-label={label}
          readOnly
          value={value}
          onFocus={(e) => e.target.select()}
        />
        <button className="btn-ghost shrink-0" onClick={onCopy}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

