import { useEffect, useState } from "react";

// Live preview of the feed cover. An empty value previews the locally-seeded
// /media/default.jpg branding art. The published feed falls back to the same
// branding cover served from DEFAULT_ARTWORK_URL (a stable external .jpg) when
// no FEED_ARTWORK_URL is set; the preview uses the local copy so it always
// renders in-app without depending on the external URL.
export default function ArtworkPreview({ value }: { value: string }) {
  const src = value.trim() || "/media/default.jpg";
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
      <span className="text-sm text-mute">
        {value.trim() ? "Custom cover" : "Default cover"}
      </span>
    </div>
  );
}

