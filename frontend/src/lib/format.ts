/** Shared display formatters used across routes. */

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const mb = bytes / (1024 * 1024);
  if (mb < 1) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${mb.toFixed(1)} MB`;
}

function splitDuration(secs: number): { h: number; m: number; s: number } {
  const rounded = Math.max(0, Math.floor(secs + 0.5));
  return { h: Math.floor(rounded / 3600), m: Math.floor((rounded % 3600) / 60), s: rounded % 60 };
}

export function formatEpisodeDuration(secs: number | null): string {
  if (secs === null || !Number.isFinite(secs)) return "-";
  const { h, m, s } = splitDuration(secs);
  if (h > 0) return `${h}:${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export function formatHoursMinutes(secs: number): string {
  if (secs < 59.5) return `${Math.max(1, Math.round(secs))}s`;
  const { h, m } = splitDuration(Math.round(secs / 60) * 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

export function formatDateTime(value: string): string {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** Lower-cased file extension without the dot ("Report.PDF" -> "pdf"). */
export function fileExt(filename: string): string {
  return filename.split(".").pop()?.toLowerCase() ?? "";
}

export function statusTag(status: string): string {
  switch (status) {
    case "done":
      return "tag-done";
    case "failed":
      return "tag-failed";
    case "cancelled":
    case "removed":
      return "tag-cancelled";
    case "processing":
      return "tag-processing";
    default:
      return "tag-queued";
  }
}
