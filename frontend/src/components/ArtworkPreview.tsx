import { useEffect, useState } from "react";

// The image a feed uses, with a line saying where it comes from.
export default function ArtworkPreview({ src, label }: { src: string; label: string }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [src]);
  return (
    <div className="mt-2 flex items-center gap-3">
      {failed ? (
        <div
          className="artwork-preview grid place-items-center text-xs text-mute bg-surface"
        >
          No image
        </div>
      ) : (
        <img
          src={src}
          alt="feed cover preview"
          className="artwork-preview"
          onError={() => setFailed(true)}
        />
      )}
      <span className="text-sm text-mute">{label}</span>
    </div>
  );
}
