import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, M4bStatus } from "../lib/api";
import { formatBytes, formatHoursMinutes } from "../lib/format";
import { useBookPollMs } from "../lib/polling";
import StatusMessage, { useStatusMessage } from "./StatusMessage";

const STATE_LABEL: Record<string, string> = {
  none: "Not built",
  queued: "Waiting to build",
  building: "Building",
  ready: "Ready",
  failed: "Build failed",
};

export default function M4bExport({ bookId, title }: { bookId: string; title: string }) {
  const qc = useQueryClient();
  const pollMs = useBookPollMs();
  const path = `/api/v1/books/${bookId}/m4b`;
  const queryKey = ["m4b", bookId];
  const { msg, clear, fail } = useStatusMessage();
  const statusQ = useQuery({
    queryKey,
    queryFn: () => api<M4bStatus>(path),
    refetchInterval: (q) =>
      q.state.data?.state === "queued" || q.state.data?.state === "building" ? pollMs : false,
  });
  const buildM = useMutation({
    mutationFn: () => api<M4bStatus>(path, { method: "POST" }),
    onSuccess: (data) => {
      clear();
      qc.setQueryData(queryKey, data);
    },
    onError: fail("Could not start the build"),
  });

  const s = statusQ.data;
  if (!s) return <StatusMessage as="p" msg={statusQ.isError ? "Audiobook status failed to load" : null} />;

  const needsRebuild = s.stale || s.state === "failed";
  const action = s.state === "none" ? "Build audiobook" : needsRebuild ? "Rebuild" : null;

  return (
    <div className="mt-3 pt-3 border-t border-line space-y-2" aria-label={`Audiobook for ${title}`}>
      <p className="text-xs text-mute">
        Audiobook: <span className="text-dim">{STATE_LABEL[s.state]}</span>
      </p>
      {s.download_available && (
        <p className="text-xs text-dim break-words">
          {s.size_bytes !== null && formatBytes(s.size_bytes)}
          {s.size_bytes !== null && s.duration_secs !== null && ", "}
          {s.duration_secs !== null && formatHoursMinutes(s.duration_secs)}
          {s.chapters_included > 0 && ` - ${s.chapters_included} of ${s.chapters_total} chapters`}
        </p>
      )}
      {s.skipped.length > 0 && (
        <div className="text-xs text-dim">
          <p>Skipped chapters:</p>
          <ul className="list-disc pl-5 break-words">
            {s.skipped.map((c) => (
              <li key={c.index}>
                {c.title}: {c.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      {s.state === "failed" && s.error && (
        <StatusMessage as="p" msg={{ ok: false, text: `Build failed: ${s.error}` }} />
      )}
      {s.stale && s.download_available && (
        <p className="text-xs text-warning">This file is out of date.</p>
      )}
      <div className="flex items-center gap-2 flex-wrap">
        {s.download_available && (
          <a
            className="btn-ghost text-xs"
            href={`${path}/download`}
            download
            aria-label={`Download audiobook for ${title}`}
          >
            Download audiobook
          </a>
        )}
        {action && (
          <button
            type="button"
            className="btn-ghost text-xs"
            disabled={buildM.isPending}
            onClick={() => buildM.mutate()}
            aria-label={`${action} for ${title}`}
          >
            {action}
          </button>
        )}
      </div>
      <StatusMessage as="p" msg={msg} />
    </div>
  );
}
