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
  if (!Number.isFinite(secs)) return "-";
  const safe = Math.max(0, secs);
  if (safe < 59.5) return `${safe === 0 ? 0 : Math.max(1, Math.round(safe))}s`;
  const { h, m } = splitDuration(Math.round(safe / 60) * 60);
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

/** "just now", "3 minutes ago"; an unparseable value is returned unchanged. */
export function formatTimeAgo(value: string, now: number = Date.now()): string {
  const then = new Date(value).getTime();
  if (!Number.isFinite(then) || !Number.isFinite(now)) return value;
  const secs = Math.max(0, Math.floor((now - then) / 1000));
  if (secs < 45) return "just now";
  const units: [number, string][] = [
    [86400, "day"],
    [3600, "hour"],
    [60, "minute"],
  ];
  for (const [size, name] of units) {
    if (secs >= size) {
      const n = Math.round(secs / size);
      return `${n} ${name}${n === 1 ? "" : "s"} ago`;
    }
  }
  return "just now";
}

export function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds)) return "-";
  const safe = Math.max(0, seconds);
  const d = Math.floor(safe / 86400);
  const h = Math.floor((safe % 86400) / 3600);
  const m = Math.floor((safe % 3600) / 60);
  return [d ? `${d}d` : "", h ? `${h}h` : "", `${m}m`].filter(Boolean).join(" ");
}
