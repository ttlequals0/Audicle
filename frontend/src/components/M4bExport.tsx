import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Book, M4bStatus } from "../lib/api";
import { formatBytes, formatHoursMinutes } from "../lib/format";
import { isM4bBusy, useBookPollMs } from "../lib/polling";
import StatusMessage, { useStatusMessage } from "./StatusMessage";

const STATE_LABEL: Record<string, string> = {
  none: "Not built",
  queued: "Waiting to build",
  building: "Building",
  ready: "Ready",
  failed: "Build failed",
};

type Row = Pick<Book, "book_id" | "title" | "m4b_state" | "m4b_stale" | "m4b_download_available">;

export default function M4bExport({ book }: { book: Row }) {
  const qc = useQueryClient();
  const pollMs = useBookPollMs();
  const path = `/api/v1/books/${book.book_id}/m4b`;
  const queryKey = ["m4b", book.book_id];
  const [open, setOpen] = useState(false);
  const { msg, clear, fail } = useStatusMessage();
  const buildM = useMutation({
    mutationFn: () => api<M4bStatus>(path, { method: "POST" }),
    onSuccess: (data) => {
      clear();
      qc.setQueryData(queryKey, data);
      qc.invalidateQueries({ queryKey: ["books"] });
    },
    onError: fail("Could not start the build"),
  });

  // The list row carries the summary; the detail is fetched only when it is shown or changing.
  const wantsDetail = open || isM4bBusy(book.m4b_state) || book.m4b_state === "failed" || buildM.isSuccess;
  const detailQ = useQuery({
    queryKey,
    queryFn: () => api<M4bStatus>(path),
    enabled: wantsDetail,
    refetchInterval: (q) => (isM4bBusy(q.state.data?.state) ? pollMs : false),
  });
  const detail = wantsDetail ? detailQ.data : undefined;
  const state = detail?.state ?? book.m4b_state;
  const stale = detail?.stale ?? book.m4b_stale;
  const downloadAvailable = detail?.download_available ?? book.m4b_download_available;
  const action =
    state === "none" ? "Build audiobook" : (stale || state === "failed") && !isM4bBusy(state) ? "Rebuild" : null;

  return (
    <div className="mt-3 pt-3 border-t border-line space-y-2" aria-label={`Audiobook for ${book.title}`}>
      <p className="text-xs text-mute">
        Audiobook: <span className="text-dim">{STATE_LABEL[state]}</span>
      </p>
      {stale && downloadAvailable && <p className="text-xs text-warning">This file is out of date.</p>}
      <div className="flex items-center gap-2 flex-wrap">
        {downloadAvailable && (
          <a
            className="btn-ghost text-xs"
            href={`${path}/download`}
            download
            aria-label={`Download audiobook for ${book.title}`}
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
            aria-label={`${action} for ${book.title}`}
          >
            {action}
          </button>
        )}
        {state !== "none" && (
          <button
            type="button"
            className="btn-ghost text-xs"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            aria-label={`Audiobook details for ${book.title}`}
          >
            Details
          </button>
        )}
      </div>
      <StatusMessage as="p" msg={msg} />
      {detail && (open || state === "failed") && <Detail s={detail} />}
    </div>
  );
}

function Detail({ s }: { s: M4bStatus }) {
  return (
    <div className="space-y-2">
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
    </div>
  );
}
