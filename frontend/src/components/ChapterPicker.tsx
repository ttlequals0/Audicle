import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, Book, BookChapter } from "../lib/api";
import { statusTag } from "../lib/format";
import { isBookBusy, useBookPollMs } from "../lib/polling";
import { Modal } from "./Modal";

const LOCKED = ["done", "queued", "processing"];

const isEnabled = (c: BookChapter) => c.selectable && !LOCKED.includes(c.status);
const defaultTicks = (chapters: BookChapter[]) =>
  new Set(chapters.filter((c) => isEnabled(c) && c.default_selected).map((c) => c.index));

interface Props {
  bookId: string;
  voice: string;
  onClose: () => void;
}

export default function ChapterPicker({ bookId, voice, onClose }: Props) {
  const qc = useQueryClient();
  const pollMs = useBookPollMs();
  const uid = useId();
  const bookQ = useQuery({
    queryKey: ["books", bookId],
    queryFn: () => api<Book>(`/api/v1/books/${bookId}`),
    refetchInterval: (q) => (q.state.data && isBookBusy(q.state.data) ? pollMs : false),
  });
  // null until the operator edits, so polling never overwrites their ticks.
  const [edited, setEdited] = useState<Set<number> | null>(null);
  const [error, setError] = useState<string | null>(null);

  const book = bookQ.data;
  const chapters = book?.chapters ?? [];
  const enabledIndexes = new Set(chapters.filter(isEnabled).map((c) => c.index));
  // Drop ticks on chapters that became locked while the picker was open.
  const ticked = [...(edited ?? defaultTicks(chapters))].filter((i) => enabledIndexes.has(i));

  const queueM = useMutation({
    mutationFn: (indexes: number[]) =>
      api<Book>(`/api/v1/books/${bookId}/chapters`, {
        method: "POST",
        body: JSON.stringify(
          voice === "random" ? { chapters: indexes } : { chapters: indexes, voice }
        ),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["books"] });
      qc.invalidateQueries({ queryKey: ["jobs"] });
      onClose();
    },
    onError: (e) =>
      setError(e instanceof ApiError ? `queue failed (HTTP ${e.status})` : (e as Error).message),
  });

  const toggle = (index: number) => {
    const next = new Set(ticked);
    if (next.has(index)) next.delete(index);
    else next.add(index);
    setEdited(next);
  };

  const selectAll = () => setEdited(new Set(enabledIndexes));
  const selectDefaults = () => setEdited(defaultTicks(chapters));
  const selectNone = () => setEdited(new Set());
  const submitSelection = () => queueM.mutate([...ticked].sort((a, b) => a - b));

  // With "random" the request omits voice and the backend reuses the book's stored voice.
  const voiceLabel =
    voice === "random"
      ? book?.voice_id
        ? `slot ${book.voice_id} (book's voice)`
        : "random"
      : voice === "last"
        ? "last used"
        : `slot ${voice}`;

  return (
    <Modal
      onClose={onClose}
      ariaLabel={book?.title ?? "Chapters"}
      panelClassName="max-w-lg"
      header={
        <div className="flex items-center justify-between gap-3 flex-wrap min-w-0 flex-1">
          <h3 className="text-sm font-bold truncate min-w-0">{book?.title ?? "Loading..."}</h3>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn-ghost text-xs whitespace-nowrap" onClick={selectAll}>
              Select all
            </button>
            <button type="button" className="btn-ghost text-xs whitespace-nowrap" onClick={selectDefaults}>
              Defaults
            </button>
            <button type="button" className="btn-ghost text-xs whitespace-nowrap" onClick={selectNone}>
              None
            </button>
          </div>
        </div>
      }
      footer={
        <>
          {error && (
            <p className="text-danger text-sm break-words w-full" role="alert">
              {error}
            </p>
          )}
          <span className="text-xs text-mute mr-auto">Voice: {voiceLabel}</span>
          <button type="button" className="btn-ghost text-xs whitespace-nowrap" onClick={onClose}>
            Close
          </button>
          <button
            type="button"
            className="btn-primary whitespace-nowrap"
            disabled={ticked.length === 0 || queueM.isPending}
            onClick={submitSelection}
          >
            {`Narrate ${ticked.length} chapter${ticked.length === 1 ? "" : "s"}`}
          </button>
        </>
      }
    >
      <div className="p-4">
        {bookQ.isError && (
          <p className="text-danger text-sm" role="alert">
            Chapters could not be loaded.
          </p>
        )}
        <ul className="space-y-1">
          {chapters.map((c) => {
            const enabled = isEnabled(c);
            const note = !c.selectable
              ? "no text"
              : c.status !== "not_queued"
                ? c.status
                : c.short
                  ? "short"
                  : null;
            return (
              <li key={c.index} className={`flex items-center gap-3 text-sm min-h-11${enabled ? "" : " text-mute"}`}>
                <input
                  id={`${uid}-c${c.index}`}
                  type="checkbox"
                  className="w-4 h-4 shrink-0 accent-accent"
                  checked={ticked.includes(c.index)}
                  disabled={!enabled}
                  onChange={() => toggle(c.index)}
                  aria-describedby={`${uid}-d${c.index}`}
                />
                <span className="text-xs text-mute w-6 shrink-0 text-right">{c.index}</span>
                <label
                  htmlFor={`${uid}-c${c.index}`}
                  className={`flex-1 min-w-0 min-h-11 flex items-center${enabled ? " cursor-pointer" : ""}`}
                >
                  <span className="truncate">{c.title}</span>
                </label>
                <span id={`${uid}-d${c.index}`} className="text-xs text-mute shrink-0">
                  {c.word_count} words
                  {note && (
                    <span className={`tag ${c.selectable && c.status !== "not_queued" ? statusTag(c.status) : "tag-cancelled"} ml-2`}>
                      {note}
                    </span>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      </div>
    </Modal>
  );
}
