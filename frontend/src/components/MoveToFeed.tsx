import { useId, useState } from "react";
import { Feed } from "../lib/api";
import { Modal } from "./Modal";

// Dialog that picks the feed an episode moves to.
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
  const uid = useId();
  return (
    <Modal
      onClose={onClose}
      ariaLabel={`Move ${title} to a feed`}
      panelClassName="max-w-md"
      header={
        <h3 className="text-sm font-bold min-w-0 break-words">
          Move to feed
        </h3>
      }
      footer={
        <>
          <button type="button" className="btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-primary"
            disabled={pending || !target}
            onClick={() => onMove(target)}
          >
            {pending ? "Moving..." : "Move"}
          </button>
        </>
      }
    >
      <div className="p-4">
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
      </div>
    </Modal>
  );
}
