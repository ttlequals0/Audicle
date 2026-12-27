import { KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { Feed } from "../lib/api";

// Inline panel (same pattern as ChapterPicker) that picks the feed an episode moves to.
export default function MoveToFeed({
  title,
  currentFeedId,
  feeds,
  isChapter,
  pending,
  error,
  onMove,
  onClose,
}: {
  title: string;
  currentFeedId: string | undefined;
  feeds: Feed[];
  isChapter: boolean;
  pending: boolean;
  error: string | null;
  onMove: (feedId: string) => void;
  onClose: () => void;
}) {
  const options = feeds.filter((f) => f.id !== currentFeedId);
  const [target, setTarget] = useState(options[0]?.id ?? "");
  const headingRef = useRef<HTMLHeadingElement>(null);
  const uid = useId();
  useEffect(() => headingRef.current?.focus(), []);
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") onClose();
  };
  return (
    <section
      role="dialog"
      aria-label={`Move ${title} to a feed`}
      className="card p-4 mt-3"
      onKeyDown={onKeyDown}
    >
      <h3 ref={headingRef} tabIndex={-1} className="text-sm font-bold mb-2">
        Move to feed
      </h3>
      {isChapter && (
        <p className="text-xs text-mute mb-2">
          This episode is a book chapter. The whole book moves with it.
        </p>
      )}
      <label className="label" htmlFor={`${uid}-feed`}>
        Target feed
      </label>
      <select
        id={`${uid}-feed`}
        className="field"
        value={target}
        onChange={(e) => setTarget(e.target.value)}
      >
        {options.map((f) => (
          <option key={f.id} value={f.id}>
            {f.title}
          </option>
        ))}
      </select>
      {error && (
        <p className="text-danger text-sm mt-2" role="alert">
          {error}
        </p>
      )}
      <div className="flex gap-2 mt-3">
        <button
          type="button"
          className="btn-primary"
          disabled={pending || !target}
          onClick={() => onMove(target)}
        >
          {pending ? "Moving..." : "Move"}
        </button>
        <button type="button" className="btn-ghost" onClick={onClose}>
          Cancel
        </button>
      </div>
    </section>
  );
}
