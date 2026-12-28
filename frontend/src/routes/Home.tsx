import { useEffect, useMemo, useRef, useState, DragEvent, FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, Book, JobRow, JobStatus, postForm, SettingsPayload, VoiceSlot } from "../lib/api";
import { fileExt, formatBytes, formatDateTime, statusTag } from "../lib/format";
import { usePersistentOpen } from "../components/CollapsibleSection";
import ActionMenu from "../components/ActionMenu";
import BooksSection from "../components/BooksSection";
import SectionToggle from "../components/SectionToggle";
import { pollIntervalMs } from "../lib/polling";
import { feedConflict, matchRule, urlHost, useFeedRules, useFeeds } from "../lib/feeds";

interface SubmitResponse {
  job_id: string;
  episode_id: string;
  chapters_detected?: boolean | null;
}

// An upload answers with a book when it was split, otherwise a queued job.
type UploadResponse = SubmitResponse | Book;

type Mode = "url" | "file";

// Kept in sync with file_extraction.ALLOWED_EXTENSIONS on the backend.
const ACCEPT = ".pdf,.docx,.epub,.md,.txt,.html,.htm,.png,.jpg,.jpeg,.webp,.tiff";
const ALLOWED_EXTS = ACCEPT.split(",").map((ext) => ext.slice(1));
// Fallback only until the live UPLOAD_MAX_MB setting loads.
const DEFAULT_MAX_UPLOAD_MB = 50;
// An accidental folder drop should not spawn hundreds of jobs.
const MAX_BATCH = 20;

type UploadState = "uploading" | "queued" | "failed";
interface UploadStatus {
  state: UploadState;
  message?: string;
}

// Name plus size identifies a file within one selection, which is also how
// duplicates are collapsed.
const fileKey = (f: File) => `${f.name}:${f.size}`;

export default function Home() {
  const [mode, setMode] = useState<Mode>("url");
  const [url, setUrl] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  // Files that were not added, with the reason, so a bad file in a drop of ten
  // does not silently disappear.
  const [rejected, setRejected] = useState<string[]>([]);
  const [statuses, setStatuses] = useState<Record<string, UploadStatus>>({});
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Reference-voice choice for this submission: "random" (default), "last", or a slot id.
  const [voice, setVoice] = useState("random");
  // Target feed: "auto" lets the server pick (existing episode, host rule, else default).
  const [pickedFeed, setPickedFeed] = useState("auto");
  const [split, setSplit] = useState(false);
  // Split fallbacks queued fine, so they leave the file list and report here.
  const [splitNotes, setSplitNotes] = useState<string[]>([]);
  const [openBookId, setOpenBookId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // Articles and the per-submission voice picker are collapsed by default; the
  // toggles are remembered across reloads.
  const [recentOpen, setRecentOpen] = usePersistentOpen("home.recents.open", false);
  const [voiceOpen, setVoiceOpen] = usePersistentOpen("home.voice.open", false);
  const [feedOpen, setFeedOpen] = usePersistentOpen("home.feed.open", false);
  const qc = useQueryClient();

  // Effective upload cap (MB) from the operator-tunable UPLOAD_MAX_MB setting, so
  // the client-side guard and the dropzone copy track what the server enforces.
  const settingsQ = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<SettingsPayload>("/api/v1/settings"),
    staleTime: 60_000,
  });
  const jobsQ = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api<JobRow[]>("/api/v1/jobs?per_page=50"),
    refetchInterval: pollIntervalMs(settingsQ.data),
  });
  // Filled reference-voice slots drive the optional per-submission voice picker.
  const slotsQ = useQuery({
    queryKey: ["voice-slots"],
    queryFn: () => api<VoiceSlot[]>("/api/v1/reference/slots"),
    staleTime: 60_000,
  });
  const filledSlots = (slotsQ.data ?? []).filter((s) => s.filled);
  // Slots-only: the backend rejects submit/upload with 400 when no voice is loaded.
  // Gate on isSuccess so the button isn't disabled while the slots query is in flight.
  const effectiveTtsBackend =
    settingsQ.data?.values.TTS_BACKEND ?? settingsQ.data?.defaults.TTS_BACKEND ?? "wrapper";
  const noVoiceLoaded =
    effectiveTtsBackend === "wrapper" && slotsQ.isSuccess && filledSlots.length === 0;
  const voiceChoiceLabel =
    voice === "random"
      ? "random"
      : voice === "last"
        ? "last used"
        : (filledSlots.find((s) => String(s.slot) === voice)?.label ?? `slot ${voice}`);
  // If the picked slot is later cleared, fall back to random so the label, the
  // select, and the submitted value can't disagree. Depend on the stable query
  // data (not the per-render filledSlots array) to avoid re-running every render.
  useEffect(() => {
    if (voice === "random" || voice === "last") return;
    const stillFilled = (slotsQ.data ?? []).some((s) => s.filled && String(s.slot) === voice);
    if (!stillFilled) setVoice("random");
  }, [slotsQ.data, voice]);
  useEffect(() => {
    if (!files.some(canSplit)) setSplit(false);
  }, [files]);

  const feedsQ = useFeeds();
  const rulesQ = useFeedRules();
  const feeds = feedsQ.data ?? [];
  const rules = rulesQ.data ?? [];
  // One feed and no rules: nothing to choose, so the picker stays out of the way.
  const showFeedPicker = feeds.length > 1 || rules.length > 0;
  // Uploads have no host, so only a typed link can hit a rule.
  const ruleFeed = useMemo(
    () => (mode === "url" ? matchRule(urlHost(url), rulesQ.data ?? []) : null),
    [mode, url, rulesQ.data]
  );
  const autoLabel = ruleFeed ? `Auto (${ruleFeed.title})` : "Auto";
  // If the picked feed is deleted meanwhile, fall back to Auto so the label,
  // the select and the submitted value cannot disagree.
  const feed =
    pickedFeed !== "auto" && feedsQ.data && !feedsQ.data.some((f) => f.id === pickedFeed)
      ? "auto"
      : pickedFeed;
  const feedChoiceLabel =
    feed === "auto" ? autoLabel : (feeds.find((f) => f.id === feed)?.title ?? autoLabel);

  const configuredMb = Number(
    settingsQ.data?.values.UPLOAD_MAX_MB ?? settingsQ.data?.defaults.UPLOAD_MAX_MB
  );
  // isFinite (not ||) so a legitimate value isn't masked by the fallback.
  const maxUploadMb = Number.isFinite(configuredMb) ? configuredMb : DEFAULT_MAX_UPLOAD_MB;
  const maxUploadBytes = maxUploadMb * 1024 * 1024;

  const onError = (e: unknown) => {
    const conflict = feedConflict(e);
    if (conflict) {
      setError(`${conflict.message} It is in the feed "${conflict.feed.title}". Move it from the Feed page.`);
    } else {
      setError((e as Error).message);
    }
  };

  const submitM = useMutation({
    mutationFn: (input: string) =>
      api<SubmitResponse>("/api/v1/submit", {
        method: "POST",
        body: JSON.stringify({ url: input, voice, ...(feed !== "auto" ? { feed } : {}) }),
      }),
    onSuccess: () => {
      setUrl("");
      setError(null);
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError,
  });

  // Files upload one at a time on purpose: the server buffers each whole file in
  // memory, so parallel uploads multiply peak memory by the number in flight.
  // One request per file also means a 409 or a 400 names exactly one file.
  const uploadM = useMutation({
    mutationFn: async (batch: File[]) => {
      // Clear last run's results so a retried file does not show its old
      // failure. A file with no status yet renders its size, as before.
      setStatuses({});
      setSplitNotes([]);
      const failed: File[] = [];
      const notes: string[] = [];
      let firstBook: string | null = null;
      for (const f of batch) {
        const key = fileKey(f);
        setStatuses((prev) => ({ ...prev, [key]: { state: "uploading" } }));
        const fd = new FormData();
        fd.append("file", f);
        fd.append("voice", voice);
        if (feed !== "auto") fd.append("feed", feed);
        if (split && canSplit(f)) fd.append("split_chapters", "true");
        try {
          const res = await postForm<UploadResponse>("/api/v1/upload", fd);
          const isBook = "book_id" in res;
          if (isBook) firstBook ??= res.book_id;
          if (!isBook && res.chapters_detected === false) {
            notes.push(`${f.name}: no chapters found, queued as one episode`);
          }
          setStatuses((prev) => ({ ...prev, [key]: { state: "queued" } }));
          if (isBook) qc.invalidateQueries({ queryKey: ["books"] });
          // Refetch per file so the queue fills in during the batch rather than
          // all at once when it ends.
          qc.invalidateQueries({ queryKey: ["jobs"] });
        } catch (e) {
          failed.push(f);
          setStatuses((prev) => ({
            ...prev,
            [key]: { state: "failed", message: uploadFailureMessage(e) },
          }));
        }
      }
      if (firstBook) setOpenBookId(firstBook);
      setSplitNotes(notes);
      return failed;
    },
    // One failure does not stop the run, so the mutation itself succeeds and
    // reports which files did not make it. Queued files leave the picker;
    // failures stay, with their reason, so they can be retried or removed.
    onSuccess: (failed) => {
      setFiles(failed);
      setRejected([]);
      setError(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    },
    onError,
  });

  // Reprocess a terminal job from Articles (uniform for url + upload; the backend
  // branches on the job url and reads the stored upload file when needed).
  const [recentMsg, setRecentMsg] = useState<string | null>(null);
  const requeueM = useMutation({
    mutationFn: (jobId: string) => api(`/api/v1/jobs/${jobId}/requeue`, { method: "POST" }),
    onSuccess: () => {
      setRecentMsg(null);
      qc.invalidateQueries({ queryKey: ["jobs"] });
      qc.invalidateQueries({ queryKey: ["books"] });
    },
    onError: (e) => {
      const status = e instanceof ApiError ? e.status : undefined;
      setRecentMsg(
        status === 409
          ? "can't reprocess: already queued, or the uploaded file is gone. re-upload it"
          : `reprocess failed${status ? ` (HTTP ${status})` : ""}`
      );
      setTimeout(() => setRecentMsg(null), 5000);
    },
  });

  // Rebuild chapters for a finished episode from its stored transcript. No TTS
  // and no re-encode, so it is seconds rather than a full reprocess.
  const chaptersM = useMutation({
    mutationFn: (episodeId: string) =>
      api<{ chapter_count: number }>(`/api/v1/episodes/${episodeId}/chapters`, {
        method: "POST",
      }),
    onSuccess: (r) => {
      setRecentMsg(`chapters regenerated (${r.chapter_count})`);
      setTimeout(() => setRecentMsg(null), 5000);
    },
    onError: (e) => {
      const status = e instanceof ApiError ? e.status : undefined;
      setRecentMsg(
        status === 422
          ? "no chapters found in the article; existing chapters kept"
          : status === 409
            ? "this episode has no transcript to take timings from"
            : `chapter regeneration failed${status ? ` (HTTP ${status})` : ""}`
      );
      setTimeout(() => setRecentMsg(null), 6000);
    },
  });

  // Remove one finished run, or clear the list in bulk. Removal only touches
  // the job row; the episode a done run produced stays in the feed. Bulk clear
  // is two-step: the first click arms a "confirm ..." label that reverts after
  // a few seconds, so a stray click never wipes the list.
  const [clearArmed, setClearArmed] = useState<"all" | "failed" | null>(null);
  const removeJobM = useMutation({
    mutationFn: (jobId: string) => api(`/api/v1/jobs/${jobId}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["jobs"] }),
    onError: (e) => {
      const status = e instanceof ApiError ? e.status : undefined;
      setRecentMsg(`remove failed${status ? ` (HTTP ${status})` : ""}`);
      setTimeout(() => setRecentMsg(null), 5000);
    },
  });
  const clearJobsM = useMutation({
    mutationFn: (scope: "all" | "failed") =>
      api(`/api/v1/jobs?scope=${scope}`, { method: "DELETE" }),
    onSuccess: () => {
      setClearArmed(null);
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
    onError: (e) => {
      setClearArmed(null);
      const status = e instanceof ApiError ? e.status : undefined;
      setRecentMsg(`clear failed${status ? ` (HTTP ${status})` : ""}`);
      setTimeout(() => setRecentMsg(null), 5000);
    },
  });
  const armClear = (scope: "all" | "failed") => {
    if (clearArmed === scope) {
      clearJobsM.mutate(scope);
      return;
    }
    setClearArmed(scope);
    setTimeout(() => setClearArmed((cur) => (cur === scope ? null : cur)), 4000);
  };

  // Cancel a queued or processing job from the queue. A processing job stops at the
  // worker's next checkpoint; a queued job is never started.
  const [cancelMsg, setCancelMsg] = useState<string | null>(null);
  const cancelM = useMutation({
    mutationFn: (jobId: string) => api(`/api/v1/jobs/${jobId}/cancel`, { method: "POST" }),
    onSuccess: () => {
      setCancelMsg(null);
      qc.invalidateQueries({ queryKey: ["jobs"] });
      qc.invalidateQueries({ queryKey: ["books"] });
    },
    onError: (e) => {
      const status = e instanceof ApiError ? e.status : undefined;
      setCancelMsg(
        status === 409
          ? "can't cancel: the job already finished"
          : `cancel failed${status ? ` (HTTP ${status})` : ""}`
      );
      setTimeout(() => setCancelMsg(null), 5000);
    },
  });

  const clearFiles = () => {
    setFiles([]);
    setRejected([]);
    setStatuses({});
    setSplitNotes([]);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const addFiles = (incoming: File[]) => {
    if (!incoming.length) return;
    setError(null);
    setSplitNotes([]);
    const reasons: string[] = [];
    const next = [...files];
    for (const f of incoming) {
      const ext = fileExt(f.name);
      const key = fileKey(f);
      if (!ALLOWED_EXTS.includes(ext)) {
        reasons.push(`${f.name}: unsupported type .${ext || "(none)"}`);
      } else if (f.size > maxUploadBytes) {
        reasons.push(`${f.name}: too large (max ${maxUploadMb} MB)`);
      } else if (next.some((existing) => fileKey(existing) === key)) {
        reasons.push(`${f.name}: already selected`);
      } else if (next.length >= MAX_BATCH) {
        reasons.push(`${f.name}: batch is limited to ${MAX_BATCH} files`);
      } else {
        next.push(f);
      }
    }
    setFiles(next);
    setRejected(reasons);
  };

  const removeFile = (key: string) => {
    setFiles(files.filter((f) => fileKey(f) !== key));
    setStatuses((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const onDrop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    setDragging(false);
    addFiles(Array.from(e.dataTransfer.files ?? []));
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (mode === "url") {
      if (url) submitM.mutate(url);
    } else if (files.length) {
      uploadM.mutate(files);
    }
  };

  const pending = submitM.isPending || uploadM.isPending;
  // Batch progress for the button label: how many of this run have finished.
  const finishedCount = Object.values(statuses).filter(
    (s) => s.state === "queued" || s.state === "failed"
  ).length;

  const jobs = jobsQ.data ?? [];
  // FIFO queue order: oldest first, so the job actually processing leads.
  const active = jobs
    .filter((j) => ["staging", "queued", "processing"].includes(j.status))
    .sort((a, b) => a.created_at.localeCompare(b.created_at));
  const history = jobs.filter((j) => !["staging", "queued", "processing"].includes(j.status));
  const failedHistoryCount = history.filter(
    (j) => j.status === "failed" || j.status === "cancelled"
  ).length;

  return (
    <div>
      <div className="pt-2 sm:pt-6 pb-2">
        <div className="text-sm font-bold text-accent mb-3">
          {mode === "url" ? "Submit article" : "Upload files"}
        </div>
        <h1 className="text-4xl font-black tracking-tight mb-2 leading-tight">
          {mode === "url" ? "Drop a link." : "Drop your files."}
          <br />
          <span className="text-accent">Get a podcast.</span>
        </h1>
        <p className="text-dim text-sm mb-6 leading-relaxed">
          {mode === "url"
            ? "Audicle reads articles aloud. Paste a URL and it joins your feed."
            : "Audicle reads files aloud. Upload as many as you like and each one joins your feed."}
        </p>

        <div className="flex border-b border-line mb-5" role="group" aria-label="Submission type">
          <button
            type="button"
            className={`tab-btn${mode === "url" ? " active" : ""}`}
            onClick={() => {
              setMode("url");
              setError(null);
            }}
          >
            Link
          </button>
          <button
            type="button"
            className={`tab-btn${mode === "file" ? " active" : ""}`}
            onClick={() => {
              setMode("file");
              setError(null);
            }}
          >
            File
          </button>
        </div>

        <form onSubmit={submit} className="space-y-3">
          {mode === "url" ? (
            <input
              type="url"
              className="hero-input"
              placeholder="https://"
              aria-label="Article URL"
              autoComplete="off"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          ) : (
            <label
              className={`dropzone block cursor-pointer${dragging ? " dropzone-drag" : ""}`}
              onDragEnter={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={(e) => {
                e.preventDefault();
                setDragging(false);
              }}
              onDrop={onDrop}
              aria-label="Upload documents or images"
            >
              <input
                ref={fileInputRef}
                type="file"
                accept={ACCEPT}
                multiple
                className="sr-only"
                onChange={(e) => {
                  addFiles(Array.from(e.target.files ?? []));
                  // Reset so picking the same file again still fires onChange.
                  e.target.value = "";
                }}
              />
              {files.length ? (
                <div className="space-y-2">
                  {files.map((f) => {
                    const key = fileKey(f);
                    const status = statuses[key];
                    return (
                      <div key={key} className="file-chip">
                        <span className="format-badge">{fileExt(f.name).toUpperCase()}</span>
                        <div className="flex-1 min-w-0 text-left">
                          <div className="truncate text-sm">{f.name}</div>
                          {status?.message ? (
                            <div className="text-xs text-danger break-words">{status.message}</div>
                          ) : null}
                        </div>
                        {status ? (
                          <span className={`tag ${uploadTag(status.state)}`}>{status.state}</span>
                        ) : (
                          <span className="text-xs text-mute shrink-0">{formatBytes(f.size)}</span>
                        )}
                        <button
                          type="button"
                          className="btn-ghost shrink-0"
                          disabled={uploadM.isPending}
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            removeFile(key);
                          }}
                          aria-label={`Remove ${f.name}`}
                        >
                          &times;
                        </button>
                      </div>
                    );
                  })}
                  <button
                    type="button"
                    className="text-xs text-mute hover:text-fg"
                    disabled={uploadM.isPending}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      clearFiles();
                      setError(null);
                    }}
                  >
                    Clear all ({files.length})
                  </button>
                </div>
              ) : (
                <>
                  <div className="text-xs text-accent mb-2">Upload files</div>
                  <div className="text-sm text-dim">Drag files here, or browse</div>
                  <div className="text-xs text-mute mt-2">
                    PDF · DOCX · EPUB · MD · TXT · HTML · images
                    <br />
                    up to {maxUploadMb} MB each, {MAX_BATCH} at a time
                  </div>
                </>
              )}
            </label>
          )}
          {mode === "file" && rejected.length > 0 && (
            <ul className="text-xs text-danger space-y-1" role="alert" aria-label="Files not added">
              {rejected.map((reason) => (
                <li key={reason} className="break-words">
                  {reason}
                </li>
              ))}
            </ul>
          )}
          {mode === "file" && splitNotes.length > 0 && (
            <ul className="text-xs text-mute space-y-1" aria-label="Split notes">
              {splitNotes.map((note) => (
                <li key={note} className="break-words">
                  {note}
                </li>
              ))}
            </ul>
          )}
          {mode === "file" && files.some(canSplit) && (
            <label className="flex items-center gap-2.5 text-sm text-dim cursor-pointer min-h-11 py-2">
              <input
                type="checkbox"
                className="w-4 h-4 shrink-0 accent-accent"
                checked={split}
                onChange={(e) => setSplit(e.target.checked)}
                disabled={uploadM.isPending}
              />
              Split into chapters
            </label>
          )}
          <button
            type="submit"
            className="btn-primary w-full"
            disabled={pending || noVoiceLoaded || (mode === "url" ? !url : !files.length)}
          >
            {uploadM.isPending
              ? `Uploading ${Math.min(finishedCount + 1, files.length)} of ${files.length}...`
              : pending
                ? "Submitting..."
                : mode === "file" && files.length > 1
                  ? `Upload ${files.length} files`
                  : "Submit"}
          </button>
          {noVoiceLoaded && (
            <p className="text-xs text-mute">
              No voice loaded. Add a voice in Settings to get started.
            </p>
          )}
          {showFeedPicker && (
            <div>
              <SectionToggle expanded={feedOpen} onToggle={() => setFeedOpen(!feedOpen)}>
                Feed: {feedChoiceLabel}
              </SectionToggle>
              {feedOpen && (
                <select
                  className="field field-select-sm mt-2"
                  value={feed}
                  onChange={(e) => setPickedFeed(e.target.value)}
                  aria-label="Feed"
                >
                  <option value="auto">Feed: {autoLabel}</option>
                  {feeds.map((f) => (
                    <option key={f.id} value={f.id}>
                      Feed: {f.title}
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}
          {effectiveTtsBackend === "wrapper" && (
            <div>
              <SectionToggle expanded={voiceOpen} onToggle={() => setVoiceOpen(!voiceOpen)}>
                Voice: {voiceChoiceLabel}
              </SectionToggle>
              {voiceOpen && (
                <>
                <select
                  className="field field-select-sm mt-2"
                  value={voice}
                  onChange={(e) => setVoice(e.target.value)}
                  aria-label="Reference voice"
                >
                  <option value="random">Voice: Random</option>
                  <option value="last">Voice: Last used</option>
                  {filledSlots.map((s) => (
                    <option key={s.slot} value={String(s.slot)}>
                      Voice: {s.label ?? `Slot ${s.slot}`}
                    </option>
                  ))}
                </select>
                {filledSlots.length === 0 && (
                  <p className="text-xs text-mute mt-1">
                    No voice loaded. Add a voice in Settings to get started.
                  </p>
                )}
                </>
              )}
            </div>
          )}
        </form>
        {error && <p className="text-danger text-sm mt-2 break-words" role="alert">{error}</p>}

        {jobsQ.isError && (
          <div className="text-danger text-sm mt-4" role="alert">
            <p>Submissions could not be loaded.</p>
            <button className="btn-ghost mt-2" onClick={() => jobsQ.refetch()}>
              Retry
            </button>
          </div>
        )}
        {!jobs.length && jobsQ.data && (
          <p className="text-sm text-mute mt-8">No submissions yet.</p>
        )}
      </div>

      {active.length > 0 && (
        <section className="mt-8">
          <div className="text-xs text-accent mb-3">Queue ({active.length})</div>
          {cancelMsg && <p className="text-xs text-danger mb-2" role="alert">{cancelMsg}</p>}
          <ul className="space-y-2">
            {active.map((j, i) => (
              <li
                key={j.id}
                className={`card p-4 flex flex-wrap sm:flex-nowrap items-start gap-3${j.status === "processing" ? " queue-row-active" : ""}`}
              >
                <span className="queue-index">{String(i + 1).padStart(2, "0")}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-xs text-dim truncate">{jobSource(j)}</p>
                  <p className="text-xs text-mute mt-1 truncate">
                    stage: {j.stage ?? "-"}
                    {progressSuffix(j)}
                  </p>
                </div>
                <div className="flex items-center justify-between sm:justify-end gap-2 w-full sm:w-auto shrink-0">
                  <span className={`tag ${statusTag(j.status)}`}>{statusLabel(j.status)}</span>
                  <button
                    className="btn-ghost text-xs"
                    disabled={cancelM.isPending}
                    onClick={() => cancelM.mutate(j.id)}
                    aria-label={`Cancel ${jobSource(j)}`}
                  >
                    Cancel
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <BooksSection voice={voice} openBookId={openBookId} onOpenBook={setOpenBookId} />

      {history.length > 0 && (
        <section className="mt-8">
          <div className="mb-3 flex items-center justify-between gap-3">
            <SectionToggle expanded={recentOpen} onToggle={() => setRecentOpen(!recentOpen)}>
              Articles ({history.length})
            </SectionToggle>
            {recentOpen && (
              <div className="flex items-center gap-1">
                {failedHistoryCount > 0 && (
                  <button
                    className={`text-xs min-w-11 px-2 ${clearArmed === "failed" ? "text-danger" : "text-mute hover:text-fg"}`}
                    onClick={() => armClear("failed")}
                    disabled={clearJobsM.isPending}
                    title="Removes failed and cancelled runs from this list. Episodes are not affected."
                  >
                    {clearArmed === "failed"
                      ? "Confirm clear failed"
                      : `Clear failed (${failedHistoryCount})`}
                  </button>
                )}
                <button
                  className={`text-xs min-w-11 px-2 ${clearArmed === "all" ? "text-danger" : "text-mute hover:text-fg"}`}
                  onClick={() => armClear("all")}
                  disabled={clearJobsM.isPending}
                  title="Removes every finished run from this list. Episodes are not affected."
                >
                  {clearArmed === "all" ? "Confirm clear all" : "Clear all"}
                </button>
              </div>
            )}
          </div>
          {recentMsg && <p className="text-xs text-danger mb-2" role="alert">{recentMsg}</p>}
          {recentOpen && (
            <ul className="space-y-2">
              {history.map((j) => {
                const duration = formatDuration(j.started_at, j.updated_at);
                return (
                <li key={j.id} className="card p-4 flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs text-mute truncate">{jobSource(j)}</p>
                    <p className="text-sm mt-1 truncate text-dim">
                      {j.episode_id} &middot; {j.stage ?? "-"}
                      {progressSuffix(j)}
                    </p>
                    {/* Own line, wrapping (not truncated), so the failure reason and
                        its fix stay readable. */}
                    {j.error && <p className="text-sm mt-1 text-danger break-words">{j.error}</p>}
                    <div className="mt-2.5">
                      <ActionMenu
                        context={jobSource(j)}
                        pending={requeueM.isPending || chaptersM.isPending}
                        actions={[
                          {
                            label: "Reprocess article",
                            hint: "re-runs the whole pipeline",
                            run: () => requeueM.mutate(j.id),
                          },
                          ...(j.status === "done" && j.episode_id
                            ? [
                                {
                                  label: "Regenerate chapters",
                                  hint: "keeps the existing audio",
                                  run: () => chaptersM.mutate(j.episode_id),
                                },
                              ]
                            : []),
                          {
                            label: "Remove from articles",
                            hint: "the episode is not affected",
                            run: () => removeJobM.mutate(j.id),
                          },
                        ]}
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap sm:flex-col items-center sm:items-end gap-x-2 gap-y-1 shrink-0">
                    <span className={`tag ${statusTag(j.status)}`}>{j.status}</span>
                    <time className="text-xs text-mute" dateTime={j.updated_at}>
                      {formatDateTime(j.updated_at)}
                    </time>
                    {duration && (
                      <span className="text-xs text-mute">took {duration}</span>
                    )}
                  </div>
                </li>
                );
              })}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}

const canSplit = (f: File) => ["epub", "pdf"].includes(fileExt(f.name));

// Processing time = claim (started_at) to last update. Null/invalid/negative
// (queued jobs, pre-0.11.0 rows) renders nothing.
function formatDuration(start: string | null, end: string): string {
  if (!start) return "";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (isNaN(ms) || ms < 0) return "";
  const secs = Math.round(ms / 1000);
  if (secs < 60) return `${secs}s`;
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return `${m}m ${s}s`;
}

function jobSource(j: JobRow): string {
  if (!j.source_filename) return j.url;
  return j.chapter === null ? j.source_filename : `${j.source_filename}, chapter ${j.chapter}`;
}

function progressSuffix(j: JobRow): string {
  if (j.progress_current != null && j.progress_total != null) {
    return ` [${j.progress_current}/${j.progress_total}]`;
  }
  return "";
}

/** Turn an upload failure into something worth showing next to a filename. */
function uploadFailureMessage(e: unknown): string {
  if (!(e instanceof ApiError)) return (e as Error).message;
  const conflict = feedConflict(e);
  if (conflict) return `already in the feed "${conflict.feed.title}". Move it from the Feed page`;
  if (e.status === 409) return "already in the feed";
  const detail = e.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "detail" in detail) {
    const inner = (detail as { detail: unknown }).detail;
    if (typeof inner === "string") return inner;
  }
  return `upload failed (HTTP ${e.status})`;
}

/** A file waiting to upload becomes a job waiting to process, so the picker
 *  borrows the queue's status vocabulary rather than inventing its own. */
function uploadTag(state: UploadState): string {
  switch (state) {
    case "uploading":
      return "tag-processing";
    case "failed":
      return "tag-failed";
    default:
      return "tag-done"; // queued
  }
}

function statusLabel(status: JobStatus): string {
  return status === "staging" ? "uploading" : status;
}
