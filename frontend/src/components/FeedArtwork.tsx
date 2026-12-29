import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ArtworkSource, Feed, postForm } from "../lib/api";
import { EPISODES_KEY, FEEDS_KEY } from "../lib/feeds";
import ArtworkPreview from "./ArtworkPreview";
import StatusMessage, { useStatusMessage } from "./StatusMessage";

const ARTWORK_SOURCE_LABEL: Record<ArtworkSource, string> = {
  upload: "Uploaded image",
  url: "Artwork URL",
  default_feed_upload: "Default feed's uploaded image",
  default_feed_url: "Default feed's artwork URL",
  builtin: "Fallback cover",
};

// Preview of the image the feed uses, plus upload and remove for the feed's own file.
export default function FeedArtwork({ feed }: { feed: Feed }) {
  const qc = useQueryClient();
  // Artwork URLs appear only in the feed and episode responses.
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: FEEDS_KEY });
    qc.invalidateQueries({ queryKey: EPISODES_KEY });
  };
  const status = useStatusMessage();
  const uploadM = useMutation({
    mutationFn: (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return postForm<Feed>(`/api/v1/feeds/${feed.id}/artwork`, fd);
    },
    onSuccess: () => {
      status.succeed("Image uploaded");
      invalidate();
    },
    onError: status.fail("Upload failed"),
  });
  const removeM = useMutation({
    mutationFn: () => api<Feed>(`/api/v1/feeds/${feed.id}/artwork`, { method: "DELETE" }),
    onSuccess: () => {
      status.succeed("Image removed");
      invalidate();
    },
    onError: status.fail("Could not remove the image"),
  });
  const busy = uploadM.isPending || removeM.isPending;
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-bold">Artwork</h4>
      <ArtworkPreview
        src={feed.artwork_image_url}
        label={`In use: ${ARTWORK_SOURCE_LABEL[feed.artwork_source]}`}
      />
      <div className="flex flex-wrap items-center gap-3">
        <label className="btn-ghost cursor-pointer" aria-disabled={busy}>
          {uploadM.isPending ? "Uploading..." : "Upload image"}
          <input
            type="file"
            accept="image/jpeg,image/png"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                status.clear();
                uploadM.mutate(file);
              }
              e.target.value = "";
            }}
          />
        </label>
        {feed.artwork_uploaded && (
          <button
            type="button"
            className="btn-ghost btn-danger"
            disabled={busy}
            onClick={() => {
              status.clear();
              removeM.mutate();
            }}
          >
            {removeM.isPending ? "Removing..." : "Remove uploaded image"}
          </button>
        )}
        <StatusMessage msg={status.msg} />
      </div>
      <p className="text-xs text-mute">
        JPEG or PNG, at least 600 px on each side. It is cropped to a square.
      </p>
    </div>
  );
}
