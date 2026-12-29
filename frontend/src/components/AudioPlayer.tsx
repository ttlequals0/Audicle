import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { parseChapters, type PlayerChapter } from "../lib/chapters";
import { formatEpisodeDuration } from "../lib/format";
import ChapterBar from "./ChapterBar";

const NO_CHAPTERS: PlayerChapter[] = [];
const SPEEDS = [0.75, 1, 1.25, 1.5, 2];
const POSITION_SAVE_INTERVAL_MS = 5000;

const STORAGE_PREFIX = "audicle:player:";
// Entries from older versions were named by the media URL, which can hold a feed key.
export function purgeLegacyPlayerEntries() {
  try {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const name = localStorage.key(i);
      if (name?.startsWith(STORAGE_PREFIX) && name.includes("%2Fmedia%2F")) localStorage.removeItem(name);
    }
  } catch {
    // Storage can be disabled.
  }
}

interface SavedPlayback {
  rate: number;
  current: number;
}

export default function AudioPlayer({
  src,
  context,
  persistenceKey,
  chaptersUrl,
}: {
  src: string;
  context?: string;
  persistenceKey: string;
  chaptersUrl?: string;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const lastSavedAt = useRef(0);
  const completed = useRef(false);
  const restored = useRef(false);
  const pendingPosition = useRef<{ storageKey: string; value: number } | null>(null);
  const [playing, setPlaying] = useState(false);
  const [current, setCurrent] = useState(0);
  const [duration, setDuration] = useState(0);
  const [rate, setRate] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const [wantedChaptersId, setWantedChaptersId] = useState<string | null>(null);
  const [chapterAttempt, setChapterAttempt] = useState(0);
  const [loadedChapters, setLoadedChapters] = useState<{
    id: string;
    list: PlayerChapter[];
    failed: boolean;
  } | null>(null);
  const storageKey = `${STORAGE_PREFIX}${encodeURIComponent(persistenceKey)}`;
  // The path names the episode; the query only carries the feed key.
  const chaptersId = chaptersUrl?.split("?")[0];
  const wantChapters = !!chaptersId && wantedChaptersId === chaptersId;

  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;
    let saved: SavedPlayback = { rate: 1, current: 0 };
    try {
      const raw = localStorage.getItem(storageKey);
      const parsed = raw ? (JSON.parse(raw) as Partial<SavedPlayback>) : null;
      if (parsed && SPEEDS.includes(parsed.rate ?? NaN)) saved.rate = parsed.rate!;
      if (parsed && Number.isFinite(parsed.current) && parsed.current! > 0) {
        saved.current = parsed.current!;
      }
    } catch {
      // Storage can be disabled or contain stale data.
    }
    el.playbackRate = saved.rate;
    setRate(saved.rate);
    setCurrent(0);
    setDuration(0);
    setPlaying(false);
    setError(null);
    lastSavedAt.current = 0;
    completed.current = false;
    restored.current = false;
    pendingPosition.current = null;

    const save = (position: number) => {
      try {
        localStorage.setItem(storageKey, JSON.stringify({ rate: el.playbackRate, current: position }));
        lastSavedAt.current = Date.now();
        pendingPosition.current = null;
      } catch {
        // Storage can be disabled or full.
      }
    };
    const restorePosition = () => {
      const nextDuration = Number.isFinite(el.duration) ? el.duration : 0;
      setDuration(nextDuration);
      // A seek before the metadata already chose the position; only the duration is missing.
      if (restored.current) return;
      restored.current = true;
      if (saved.current > 0 && nextDuration > 0 && saved.current < nextDuration) {
        el.currentTime = saved.current;
        setCurrent(saved.current);
      } else {
        setCurrent(el.currentTime);
      }
    };
    const onTime = () => {
      setCurrent(el.currentTime);
      if (!completed.current && Date.now() - lastSavedAt.current >= POSITION_SAVE_INTERVAL_MS) {
        save(el.currentTime);
      }
    };
    const onPlay = () => {
      completed.current = false;
      setPlaying(true);
      setError(null);
    };
    const onPause = () => {
      setPlaying(false);
      save(completed.current ? 0 : el.currentTime);
    };
    const onEnded = () => {
      completed.current = true;
      setPlaying(false);
      setCurrent(0);
      save(0);
    };
    const onError = () => {
      setPlaying(false);
      setError(`Unable to play${context ? ` ${context}` : " this episode"}.`);
    };
    if (el.readyState >= 1) restorePosition();
    el.addEventListener("timeupdate", onTime);
    el.addEventListener("loadedmetadata", restorePosition);
    el.addEventListener("play", onPlay);
    el.addEventListener("pause", onPause);
    el.addEventListener("ended", onEnded);
    el.addEventListener("error", onError);
    return () => {
      if (restored.current) save(completed.current ? 0 : el.currentTime);
      el.removeEventListener("timeupdate", onTime);
      el.removeEventListener("loadedmetadata", restorePosition);
      el.removeEventListener("play", onPlay);
      el.removeEventListener("pause", onPause);
      el.removeEventListener("ended", onEnded);
      el.removeEventListener("error", onError);
    };
  }, [src, storageKey, context]);

  // Fetch once per episode: on first play or when the list is first opened.
  useEffect(() => {
    if (!chaptersUrl || !chaptersId || !wantChapters) return;
    let stale = false;
    api<unknown>(chaptersUrl)
      .then((json) => !stale && setLoadedChapters({ id: chaptersId, list: parseChapters(json), failed: false }))
      .catch(() => !stale && setLoadedChapters({ id: chaptersId, list: [], failed: true }));
    return () => {
      stale = true;
    };
  }, [chaptersUrl, chaptersId, wantChapters, chapterAttempt]);

  const requestChapters = useCallback(() => setWantedChaptersId(chaptersId ?? null), [chaptersId]);

  const toggle = () => {
    const el = audioRef.current;
    if (!el) return;
    if (el.paused) {
      requestChapters();
      document.querySelectorAll("audio[data-audicle-player]").forEach((other) => {
        if (other !== el) (other as HTMLAudioElement).pause();
      });
      setError(null);
      void el.play().catch(() => {
        setPlaying(false);
        setError(`Unable to play${context ? ` ${context}` : " this episode"}.`);
      });
    } else {
      el.pause();
    }
  };

  const seek = (value: number) => {
    const el = audioRef.current;
    if (!el) return;
    el.currentTime = value;
    completed.current = false;
    restored.current = true;
    setCurrent(value);
    pendingPosition.current = { storageKey, value };
    if (Date.now() - lastSavedAt.current >= POSITION_SAVE_INTERVAL_MS) flushSeek();
  };

  const flushSeek = () => {
    const el = audioRef.current;
    const pending = pendingPosition.current;
    if (!el || !pending) return;
    if (pending.storageKey !== storageKey) {
      pendingPosition.current = null;
      return;
    }
    try {
      const raw = localStorage.getItem(storageKey);
      const saved = raw ? (JSON.parse(raw) as Partial<SavedPlayback>) : {};
      localStorage.setItem(
        storageKey,
        JSON.stringify({ rate: saved.rate ?? el.playbackRate, current: el.currentTime })
      );
      lastSavedAt.current = Date.now();
      pendingPosition.current = null;
    } catch {
      // Storage can be disabled or contain stale data.
    }
  };

  const skip = (delta: number) => {
    const el = audioRef.current;
    if (!el) return;
    seek(Math.min(Math.max(0, el.currentTime + delta), duration || Number.MAX_SAFE_INTEGER));
    flushSeek();
  };

  const cycleRate = () => {
    const el = audioRef.current;
    if (!el) return;
    const next = SPEEDS[(SPEEDS.indexOf(rate) + 1) % SPEEDS.length];
    el.playbackRate = next;
    setRate(next);
    try {
      const raw = localStorage.getItem(storageKey);
      const saved = raw ? (JSON.parse(raw) as Partial<SavedPlayback>) : {};
      localStorage.setItem(
        storageKey,
        JSON.stringify({
          ...saved,
          rate: next,
          current: restored.current ? el.currentTime : saved.current ?? 0,
        })
      );
      lastSavedAt.current = Date.now();
    } catch {
      // Storage can be disabled or stale.
    }
  };

  const chapterState = chaptersId && loadedChapters?.id === chaptersId ? loadedChapters : null;
  const chapters = chapterState?.list ?? NO_CHAPTERS;
  const chaptersFailed = chapterState?.failed ?? false;
  const showChapterBar = !!chaptersUrl && !chaptersFailed && (!chapterState || chapters.length > 0);
  const tickFractions = useMemo(
    () =>
      duration
        ? chapters.filter((c) => c.startTime > 0 && c.startTime < duration).map((c) => c.startTime / duration)
        : [],
    [chapters, duration],
  );
  const seekChapter = (seconds: number) => {
    seek(seconds);
    flushSeek();
  };
  const pct = duration ? (current / duration) * 100 : 0;
  const accessibleContext = context ? ` ${context}` : "";

  return (
    <div className="audio-player">
      <audio key={`${src}:${persistenceKey}`} ref={audioRef} src={src} preload="metadata" data-audicle-player />
      <div className="audio-transport">
        <button
          className="audio-toggle"
          onClick={toggle}
          aria-label={`${playing ? "Pause" : "Play"}${accessibleContext}`}
        >
          {playing ? (
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <rect x="6" y="5" width="4" height="14" rx="1" fill="currentColor" />
              <rect x="14" y="5" width="4" height="14" rx="1" fill="currentColor" />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path d="M7 5l12 7-12 7z" fill="currentColor" />
            </svg>
          )}
        </button>
        <button className="audio-skip" onClick={() => skip(-15)} aria-label={`Back 15 seconds${accessibleContext}`}>
          -15
        </button>
        <div className="audio-scrub-wrap">
          {tickFractions.map((f, i) => (
            <span key={i} className="audio-tick" aria-hidden="true" style={{ "--tick": f } as React.CSSProperties} />
          ))}
        <input
          type="range"
          className="audio-scrub"
          min={0}
          max={duration || 0}
          step={0.1}
          value={current}
          onChange={(e) => seek(Number(e.target.value))}
          onPointerUp={flushSeek}
          onKeyUp={flushSeek}
          onBlur={flushSeek}
          style={{ "--pct": `${pct}%` } as React.CSSProperties}
          aria-label={`Seek${accessibleContext}`}
          aria-valuetext={`${formatEpisodeDuration(current)} of ${formatEpisodeDuration(duration)}`}
        />
        </div>
        <button className="audio-skip" onClick={() => skip(15)} aria-label={`Forward 15 seconds${accessibleContext}`}>
          +15
        </button>
      </div>
      <div className="audio-meta">
        <span className="text-xs text-mute audio-time">
          {formatEpisodeDuration(current)}/{formatEpisodeDuration(duration)}
        </span>
        <button
          className="audio-rate text-xs"
          onClick={cycleRate}
          aria-label={`Playback speed ${rate} times${accessibleContext}. Change speed`}
        >
          {rate}x
        </button>
      </div>
      {showChapterBar && (
        <ChapterBar
          chapters={chapters}
          loaded={!!chapterState}
          time={current}
          canSeek={duration > 0}
          onSeek={seekChapter}
          onOpen={requestChapters}
        />
      )}
      {chaptersFailed && (
        <div className="audio-error audio-chapter-retry" role="alert">
          <p>Could not load chapters.</p>
          <button
            type="button"
            className="btn-ghost"
            onClick={() => {
              setLoadedChapters(null);
              setChapterAttempt((n) => n + 1);
            }}
          >
            Retry chapters
          </button>
        </div>
      )}
      {error && <p className="audio-error" role="alert">{error}</p>}
    </div>
  );
}
