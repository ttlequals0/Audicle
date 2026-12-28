import { useEffect, useId, useRef, useState } from "react";
import { formatEpisodeDuration } from "../lib/format";
import {
  currentChapterIndex,
  nextChapterTarget,
  prevChapterTarget,
  type PlayerChapter,
} from "../lib/chapters";

function Chevron({ direction, className }: { direction: "left" | "right" | "down"; className?: string }) {
  const points = { left: "15 6 9 12 15 18", right: "9 6 15 12 9 18", down: "6 9 12 15 18 9" }[direction];
  return (
    <svg
      viewBox="0 0 24 24"
      width="16"
      height="16"
      aria-hidden="true"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <polyline points={points} />
    </svg>
  );
}

export default function ChapterBar({
  chapters,
  loaded,
  time,
  canSeek,
  onSeek,
  onOpen,
}: {
  chapters: PlayerChapter[];
  loaded: boolean;
  time: number;
  canSeek: boolean;
  onSeek: (seconds: number) => void;
  onOpen: () => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const index = currentChapterIndex(chapters, time);
  const prev = prevChapterTarget(chapters, index, time);
  const next = nextChapterTarget(chapters, index);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      setOpen(false);
      triggerRef.current?.focus();
    };
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

  const toggle = () => {
    if (!open) onOpen();
    setOpen((v) => !v);
  };

  let label: React.ReactNode = "Chapters";
  if (loaded && index >= 0) {
    label = (
      <>
        <span className="audio-chapter-count">
          {index + 1}/{chapters.length}
        </span>{" "}
        <span className="audio-chapter-title">{chapters[index].title}</span>
      </>
    );
  } else if (loaded) {
    label = `${chapters.length} ${chapters.length === 1 ? "chapter" : "chapters"}`;
  }

  return (
    <div ref={rootRef} className="audio-chapters">
      <button
        type="button"
        className="audio-skip"
        aria-label="Previous chapter"
        disabled={!canSeek || prev === null}
        onClick={() => prev !== null && onSeek(prev)}
      >
        <Chevron direction="left" />
      </button>
      <button
        ref={triggerRef}
        type="button"
        className="audio-chapter-trigger"
        aria-expanded={open}
        aria-controls={listId}
        onClick={toggle}
      >
        {label}
        <Chevron direction="down" className={`audio-chapter-chevron${open ? " is-open" : ""}`} />
      </button>
      <button
        type="button"
        className="audio-skip"
        aria-label="Next chapter"
        disabled={!canSeek || next === null}
        onClick={() => next !== null && onSeek(next)}
      >
        <Chevron direction="right" />
      </button>
      {open &&
        (loaded ? (
          <ul id={listId} aria-label="Chapters" className="audio-chapter-list">
            {chapters.map((c, i) => (
              <li key={`${c.startTime}-${i}`}>
                <button
                  type="button"
                  className="audio-chapter-row"
                  aria-current={i === index ? "true" : undefined}
                  onClick={() => {
                    onSeek(c.startTime);
                    setOpen(false);
                    triggerRef.current?.focus();
                  }}
                >
                  <span className="audio-chapter-name">
                    <span className="audio-chapter-num">{i + 1}.</span>
                    <span className="audio-chapter-title">{c.title}</span>
                  </span>
                  <span className="audio-chapter-start">{formatEpisodeDuration(c.startTime)}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p id={listId} className="audio-chapter-status" role="status">
            Loading chapters...
          </p>
        ))}
    </div>
  );
}
