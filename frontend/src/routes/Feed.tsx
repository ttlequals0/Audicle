import { useEffect, useRef, useState } from "react";
import { keepPreviousData, useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, apiList, Episode, MoveEpisodeResponse } from "../lib/api";
import { errorMessage, EPISODES_KEY, useFeeds, useInvalidateFeedData } from "../lib/feeds";
import { useSettings } from "../lib/settings";
import { useCopy } from "../lib/useCopy";
import { fileExt, formatBytes, formatDateTime, formatEpisodeDuration } from "../lib/format";
import ActionMenu from "../components/ActionMenu";
import AudioPlayer from "../components/AudioPlayer";
import FeedUrlActions from "../components/FeedUrlActions";
import MoveToFeed from "../components/MoveToFeed";
import { useConfirm } from "../components/useConfirm";

// Cards are tall (artwork, player, action row), so a page is about a screen of
// scrolling. The endpoint caps per_page at 500.
const PER_PAGE = 25;

export default function Feed() {
  const { copied, failed: copyError, copy } = useCopy();
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionFailed, setActionFailed] = useState(false);
  const [page, setPage] = useState(1);
  // Feed id the list is filtered to; null shows every feed.
  const [pickedFeed, setPickedFeed] = useState<string | null>(null);
  const [moveId, setMoveId] = useState<string | null>(null);
  const [moveError, setMoveError] = useState<string | null>(null);
  // qInput is what the box shows; q is the debounced value the server sees.
  const [qInput, setQInput] = useState("");
  const [q, setQ] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const clearSearch = () => {
    setQInput("");
    searchRef.current?.focus();
  };

  useEffect(() => {
    const timer = setTimeout(() => {
      // Both in one callback so they land in a single render. A new search
      // restarts at page 1, because page 4 of the old list is almost never
      // page 4 of the new one. Setting the page in its own effect would fetch
      // the old page number against the new term first.
      setQ(qInput.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [qInput]);
  const qc = useQueryClient();
  const invalidateFeedData = useInvalidateFeedData();
  // The subscribe URL is slug-derived from FEED_TITLE and built server-side
  // (against the configured BASE_URL, the public feed host), so the client
  // never reimplements slugify and always shows the real feed URL.
  const settingsQ = useSettings();
  const feedUrl = settingsQ.data?.feed_url ?? "";
  const feedsQ = useFeeds();
  const feeds = feedsQ.data ?? [];
  // With one feed there is no filter and no feed tags on episodes.
  const multiFeed = feeds.length > 1;
  // A filtered feed that no longer exists (deleted elsewhere) would show an empty list.
  const feedFilter =
    pickedFeed && feedsQ.data && !feedsQ.data.some((f) => f.id === pickedFeed) ? null : pickedFeed;
  const activeFeed = feeds.find((f) => f.id === feedFilter) ?? null;
  const toggleFeed = (id: string) => {
    setPickedFeed(feedFilter === id ? null : id);
    setPage(1);
  };

  const onActionError = (verb: string) => (err: unknown) => {
    setActionFailed(true);
    const status = (err as { status?: number })?.status;
    const reason = (err as { reason?: string | null })?.reason ?? null;
    const label = verb.charAt(0).toUpperCase() + verb.slice(1);
    // A reprocess 409 means the URL is already in flight; other 409s carry their own reason.
    let message: string;
    if (verb === "reprocess" && status === 409) message = "already queued or processing for that URL";
    else if (reason) message = `${label} failed: ${reason}`;
    else message = `${label} failed${status ? ` (HTTP ${status})` : ""}`;
    setActionMsg(message);
    // A sentence with a reason needs longer to read.
    setTimeout(() => setActionMsg(null), reason ? 10000 : 4000);
  };

  const episodesQ = useQuery({
    queryKey: [...EPISODES_KEY, page, q, feedFilter],
    queryFn: () =>
      apiList<Episode>(
        `/api/v1/episodes?page=${page}&per_page=${PER_PAGE}` +
          (q ? `&q=${encodeURIComponent(q)}` : "") +
          (feedFilter ? `&feed=${encodeURIComponent(feedFilter)}` : "")
      ),
    // Keep the current page on screen while the next one loads instead of
    // blanking the list on every click.
    placeholderData: keepPreviousData,
  });

  const { ask, dialog } = useConfirm();

  const deleteM = useMutation({
    mutationFn: (id: string) =>
      api(`/api/v1/episodes/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: EPISODES_KEY }),
    onError: onActionError("delete"),
  });

  const reprocessM = useMutation({
    mutationFn: (ep: Episode) =>
      ep.source_type === "upload"
        ? // Uploaded episodes re-run from the stored original on disk -- their
          // original_url is a synthetic upload:// id, not a submittable URL.
          api(`/api/v1/upload/${ep.id}/reprocess`, { method: "POST" })
        : api("/api/v1/submit", {
            method: "POST",
            body: JSON.stringify({ url: ep.original_url, reprocess: true }),
          }),
    onSuccess: () => {
      setActionFailed(false);
      setActionMsg("reprocess queued");
      setTimeout(() => setActionMsg(null), 4000);
      qc.invalidateQueries({ queryKey: EPISODES_KEY });
    },
    onError: onActionError("reprocess"),
  });

  // Rebuild chapters from the stored transcript. No TTS and no re-encode, so
  // it is seconds rather than a full reprocess.
  const chaptersM = useMutation({
    mutationFn: (id: string) =>
      api<{ chapter_count: number }>(`/api/v1/episodes/${id}/chapters`, { method: "POST" }),
    onSuccess: (r) => {
      setActionFailed(false);
      setActionMsg(`chapters regenerated (${r.chapter_count})`);
      setTimeout(() => setActionMsg(null), 5000);
      qc.invalidateQueries({ queryKey: EPISODES_KEY });
    },
    onError: onActionError("chapter regeneration"),
  });

  const moveM = useMutation({
    mutationFn: ({ id, feed }: { id: string; feed: string }) =>
      api<MoveEpisodeResponse>(`/api/v1/episodes/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ feed }),
      }),
    onSuccess: (r) => {
      setMoveId(null);
      setMoveError(null);
      setActionFailed(false);
      const n = r.moved_episode_ids.length;
      setActionMsg(`moved ${n} episode${n === 1 ? "" : "s"} to ${r.feed.title}`);
      setTimeout(() => setActionMsg(null), 5000);
      invalidateFeedData();
    },
    onError: (e) => setMoveError(errorMessage(e, "move failed")),
  });

  // Return focus to the row's actions menu so keyboard users keep their place.
  const closeMove = (id: string) => {
    setMoveId(null);
    document
      .querySelector<HTMLElement>(`#episode-${id} button[aria-label^="Redo actions"]`)
      ?.focus();
  };

  const episodes = episodesQ.data?.items ?? [];
  const total = episodesQ.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PER_PAGE));

  // Deleting the last episode on the last page leaves `page` past the end;
  // land on the new last page rather than an empty list.
  useEffect(() => {
    if (page > totalPages) setPage(totalPages);
  }, [page, totalPages]);

  const goToPage = (next: number) => {
    setPage(next);
    window.scrollTo({ top: 0 });
  };

  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 mb-3">
        <h1 className="text-2xl font-black tracking-tight shrink-0">Feed</h1>
        <div className="text-xs text-mute min-w-0 text-right">
          {q ? `${total} matching` : `${total} episode${total === 1 ? "" : "s"}`}
          {activeFeed ? ` in ${activeFeed.title}` : ""}
        </div>
      </div>

      {feeds.length > 0 ? (
        <ul className="space-y-2 mb-5" aria-label="Feeds">
          {feeds.map((f) => (
            <li key={f.id} className="card p-3 flex flex-wrap sm:flex-nowrap items-center gap-x-3 gap-y-2">
              {multiFeed ? (
                <button
                  type="button"
                  className="flex-1 min-w-0 flex items-center gap-3 text-left min-h-11 hover:text-accent"
                  aria-pressed={feedFilter === f.id}
                  aria-label={`Show only ${f.title}`}
                  onClick={() => toggleFeed(f.id)}
                >
                  <FeedArtwork url={f.artwork_image_url} />
                  <span className="min-w-0 flex-1">
                    <span className={`text-sm font-bold truncate block ${feedFilter === f.id ? "text-accent" : ""}`}>
                      {f.title}
                    </span>
                    <span className="text-xs text-mute">
                      {f.episode_count} episode{f.episode_count === 1 ? "" : "s"}
                      {feedFilter === f.id ? ", showing" : ""}
                    </span>
                  </span>
                </button>
              ) : (
                <div className="flex-1 min-w-0 flex items-center gap-3">
                  <FeedArtwork url={f.artwork_image_url} />
                  <div className="min-w-0 flex-1">
                    <span className="text-sm font-bold truncate block">{f.title}</span>
                    <span className="text-xs text-mute">
                      {f.episode_count} episode{f.episode_count === 1 ? "" : "s"}
                    </span>
                  </div>
                </div>
              )}
              <FeedUrlActions
                title={f.title}
                url={f.feed_url}
                remoteUrl={f.remote_feed_url}
                className="w-full sm:w-auto justify-end"
              />
            </li>
          ))}
        </ul>
      ) : (
        <>
          <button
            className="btn-ghost w-full mb-2 flex items-center justify-center gap-2"
            onClick={() => copy(feedUrl)}
            disabled={!feedUrl}
          >
            {copied ? "Copied" : "Copy feed URL"}
          </button>
          {copyError && <p className="text-danger text-sm mb-2" role="alert">Could not copy the feed URL. Copy it from Settings.</p>}
          {/* URL is redundant with the copy button on mobile (and gets cut off), so
              hide it there; show it on wider screens where there's room. */}
          <p className="text-xs text-mute truncate mb-5 hidden sm:block" title={feedUrl} role={settingsQ.isError ? "alert" : undefined}>
            {feedUrl || (settingsQ.isError ? "feed URL unavailable" : "loading...")}
          </p>
        </>
      )}

      <div className="search-wrap mb-4">
        <span className="search-icon" aria-hidden="true" />
        <input
          ref={searchRef}
          type="search"
          className="field"
          placeholder="Search title or URL"
          autoComplete="off"
          value={qInput}
          onChange={(e) => setQInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Escape") clearSearch(); }}
          aria-label="Search episodes"
        />
        {qInput && (
          <button
            type="button"
            className="search-clear"
            onClick={clearSearch}
            aria-label="Clear search"
          >
            &times;
          </button>
        )}
      </div>

      {actionMsg && <p className={`text-sm mb-3 ${actionFailed ? "text-danger" : "text-accent"}`} role={actionFailed ? "alert" : "status"}>{actionMsg}</p>}
      {episodesQ.isLoading && <p className="text-mute text-sm" role="status" aria-live="polite">Loading episodes...</p>}
      {episodesQ.isError && (
        <div className="text-danger text-sm mb-3" role="alert">
          <p>Episodes could not be loaded.</p>
          <button className="btn-ghost mt-2" onClick={() => episodesQ.refetch()}>
            Retry
          </button>
        </div>
      )}
      {episodes.length === 0 && !episodesQ.isLoading && !episodesQ.isError && (
        <p className="text-mute text-sm">
          {q
            ? `No episodes match "${q}"${activeFeed ? ` in ${activeFeed.title}` : ""}.`
            : activeFeed
              ? `No episodes in ${activeFeed.title} yet.`
              : "No episodes yet."}
        </p>
      )}

      <div className="space-y-3">
        {episodes.map((ep) => (
          <article
            key={ep.id}
            id={`episode-${ep.id}`}
            className="card p-4"
            aria-label={`Episode ${ep.title ?? ep.source_filename ?? sourceDomain(ep.original_url)}`}
          >
            <div className="flex gap-3">
              <EpisodeArtwork ep={ep} fallbackUrl={feeds.find((f) => f.id === ep.feed?.id)?.artwork_image_url} />
              <div className="flex-1 min-w-0">
                <div className="flex flex-wrap items-start gap-2 mb-1">
                  {ep.source_type === "upload" ? (
                    // No real link for an uploaded document; render the title as text.
                    <span className="text-sm font-bold leading-snug line-clamp-2 flex-1 min-w-[10rem] sm:min-w-0">
                      {ep.title ?? ep.source_filename ?? "Uploaded document"}
                    </span>
                  ) : (
                    <a
                      href={ep.original_url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-sm font-bold leading-snug hover:text-accent line-clamp-2 flex-1 min-w-[10rem] sm:min-w-0"
                    >
                      {ep.title ?? ep.original_url}
                    </a>
                  )}
                  {multiFeed && ep.feed && (
                    <button
                      type="button"
                      className="feed-pill-btn order-last sm:order-none sm:max-w-[50%] sm:shrink"
                      aria-pressed={feedFilter === ep.feed.id}
                      aria-label={`Feed ${ep.feed.title}: filter by this feed`}
                      onClick={() => toggleFeed(ep.feed!.id)}
                    >
                      <span className="format-badge normal-case max-w-full truncate">
                        {ep.feed.title}
                      </span>
                    </button>
                  )}
                  <span className="tag tag-done">done</span>
                </div>
                <div className="text-xs text-mute flex items-center gap-1.5 min-w-0">
                  {ep.author ? <span className="min-w-0 max-w-[60%] shrink-0 truncate">{ep.author} ·</span> : null}
                  {ep.source_type === "upload" ? (
                    <>
                      <span className="format-badge">
                        {(fileExt(ep.source_filename ?? "") || "file").toUpperCase()}
                      </span>
                      <span className="truncate">{ep.source_filename ?? "uploaded document"}</span>
                    </>
                  ) : (
                    <span className="truncate">{sourceDomain(ep.original_url)}</span>
                  )}
                </div>
                <div className="text-xs text-mute mt-0.5">
                  <time dateTime={ep.pub_date}>{formatDateTime(ep.pub_date)}</time>
                  {" · "}
                  {formatEpisodeDuration(ep.duration_secs)}
                  {ep.audio_size_bytes ? ` · ${formatBytes(ep.audio_size_bytes)}` : ""}
                  {ep.voice_label ? (
                    <>
                      {" · voice: "}
                      <span className="text-accent">{ep.voice_label}</span>
                    </>
                  ) : null}
                </div>
              </div>
            </div>
            <div className="mt-3 pt-3 border-t border-line">
              <AudioPlayer
                src={ep.audio_url}
                context={ep.title ?? ep.source_filename ?? sourceDomain(ep.original_url)}
                persistenceKey={`${ep.id}:${ep.updated_at}`}
                chaptersUrl={ep.chapters_url ?? undefined}
              />
            </div>
            <div className="flex flex-wrap gap-2 mt-3">
              <ActionMenu
                label="View"
                context={ep.title ?? ep.source_filename ?? sourceDomain(ep.original_url)}
                actions={[
                  {
                    label: "Transcript",
                    hint: "webvtt with cue timings",
                    href: ep.transcript_url,
                  },
                  ...(ep.chapters_url
                    ? [
                        {
                          label: "Chapters",
                          hint: "podcasting 2.0 json",
                          href: ep.chapters_url,
                        },
                      ]
                    : []),
                  ...(ep.text_url
                    ? [
                        {
                          label: "Cleaned text",
                          hint: "the article as narrated",
                          href: ep.text_url,
                        },
                      ]
                    : []),
                ]}
              />
              <ActionMenu
                context={ep.title ?? ep.source_filename ?? sourceDomain(ep.original_url)}
                pending={reprocessM.isPending || chaptersM.isPending}
                actions={[
                  {
                    label: "Reprocess article",
                    hint: "re-runs the whole pipeline",
                    run: (trigger) =>
                      ask(
                        {
                          title: `Reprocess "${ep.title ?? ep.source_filename ?? ep.original_url}"?`,
                          confirmLabel: "Reprocess",
                          busyLabel: "Reprocessing...",
                          destructive: false,
                          onConfirm: () => reprocessM.mutateAsync(ep),
                        },
                        trigger
                      ),
                  },
                  {
                    label: "Regenerate chapters",
                    hint: "keeps the existing audio",
                    run: () => chaptersM.mutate(ep.id),
                  },
                  ...(multiFeed
                    ? [
                        {
                          label: "Move to feed...",
                          hint: "publish it in another feed",
                          run: () => {
                            setMoveError(null);
                            setMoveId(ep.id);
                          },
                        },
                      ]
                    : []),
                ]}
              />
              <button
                className="btn-ghost btn-danger ml-auto"
                disabled={deleteM.isPending}
                aria-label={`Delete ${ep.title ?? ep.source_filename ?? ep.original_url}`}
                onClick={(e) =>
                  ask(
                    {
                      title: `Delete episode "${ep.title ?? ep.source_filename ?? ep.original_url}"?`,
                      confirmLabel: "Delete",
                      busyLabel: "Deleting...",
                      onConfirm: () => deleteM.mutateAsync(ep.id),
                    },
                    e
                  )
                }
              >
                Delete
              </button>
            </div>
            {moveId === ep.id && (
              <MoveToFeed
                title={ep.title ?? ep.source_filename ?? sourceDomain(ep.original_url)}
                currentFeedId={ep.feed?.id}
                feeds={feeds}
                isChapter={ep.book_id != null}
                pending={moveM.isPending}
                error={moveError}
                onMove={(feed) => moveM.mutate({ id: ep.id, feed })}
                onClose={() => closeMove(ep.id)}
              />
            )}
          </article>
        ))}
      </div>

      {totalPages > 1 && (
        <nav className="pager" aria-label="Episode pages">
          <button className="btn-ghost" disabled={page <= 1} onClick={() => goToPage(page - 1)}>
            &lsaquo; Prev
          </button>
          <span className="text-xs text-mute" aria-live="polite">
            PAGE {String(page).padStart(2, "0")} / {String(totalPages).padStart(2, "0")}
          </span>
          <button
            className="btn-ghost"
            disabled={page >= totalPages}
            onClick={() => goToPage(page + 1)}
          >
            Next &rsaquo;
          </button>
        </nav>
      )}
      {dialog}
    </div>
  );
}

type ArtworkProps = {
  src?: string | null;
  tile: boolean;
  small?: boolean;
  onError?: () => void;
};

/** Cover image, or the green tile when `tile` is set; `small` is the 44 px feed-row size. */
function Artwork({ src, tile, small, onError }: ArtworkProps) {
  const className = small ? "artwork artwork-sm" : "artwork";
  if (tile) {
    return <div className={className} style={{ background: "var(--audicle-color-primary)" }} />;
  }
  return (
    <img
      src={src ?? undefined}
      alt=""
      {...(small ? { width: 44, height: 44, loading: "lazy" as const, decoding: "async" as const } : {})}
      className={className}
      referrerPolicy="no-referrer"
      onError={onError}
    />
  );
}

/**
 * Per-episode artwork, from the URL the API returns (the episode's own JPG, else
 * the feed's cover or the same fallback podcast apps get). Falls back to a green
 * tile only if no image loads.
 */
function EpisodeArtwork({ ep, fallbackUrl }: { ep: Episode; fallbackUrl: string | undefined }) {
  const [stage, setStage] = useState<"episode" | "default" | "fallback">("episode");
  useEffect(() => {
    setStage("episode");
  }, [ep.id, ep.artwork_url, fallbackUrl]);
  return (
    <Artwork
      src={stage === "episode" ? ep.artwork_url : fallbackUrl}
      tile={stage === "fallback"}
      onError={() =>
        setStage((s) => (s === "episode" && fallbackUrl && fallbackUrl !== ep.artwork_url ? "default" : "fallback"))
      }
    />
  );
}

/** Decorative cover beside a feed row's title; the green tile stands in when there is no image. */
function FeedArtwork({ url }: { url: string | null | undefined }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
  }, [url]);
  return <Artwork small src={url} tile={!url || failed} onError={() => setFailed(true)} />;
}

function sourceDomain(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}
