import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, Feed } from "../../lib/api";
import { useFeeds, useInvalidateFeedData } from "../../lib/feeds";
import { SETUP_STATE_KEY } from "../../lib/setup";
import FeedArtwork from "../FeedArtwork";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

export default function FeedStep() {
  const qc = useQueryClient();
  const invalidateFeeds = useInvalidateFeedData();
  const feedsQ = useFeeds();
  const feed = feedsQ.data?.find((f) => f.is_default);
  const [edits, setEdits] = useState<Partial<Record<"title" | "author" | "artwork_url", string>>>({});
  const status = useStatusMessage();

  const value = (k: "title" | "author" | "artwork_url") => edits[k] ?? feed?.[k] ?? "";
  const set = (k: "title" | "author" | "artwork_url", v: string) => {
    setEdits((e) => ({ ...e, [k]: v }));
    status.clear();
  };

  const saveM = useMutation({
    mutationFn: () =>
      api<Feed>(`/api/v1/feeds/${feed!.id}`, {
        method: "PATCH",
        body: JSON.stringify(
          Object.fromEntries(Object.entries(edits).map(([k, v]) => [k, v.trim()]))
        ),
      }),
    onSuccess: () => {
      status.succeed("Saved");
      invalidateFeeds();
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
    },
    onError: status.fail("Save failed"),
  });

  const canSave = !saveM.isPending && !!feed && Object.keys(edits).length > 0 && !!value("title").trim();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (canSave) saveM.mutate();
  };

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <p className="text-sm text-mute">Name your podcast. Everything else keeps its default and can change later.</p>
      <div>
        <label className="label" htmlFor="setup-feed-title">
          Title
        </label>
        <input id="setup-feed-title" className="field" value={value("title")} onChange={(e) => set("title", e.target.value)} />
      </div>
      <div>
        <label className="label" htmlFor="setup-feed-author">
          Author
        </label>
        <input id="setup-feed-author" className="field" value={value("author")} onChange={(e) => set("author", e.target.value)} />
      </div>
      <div>
        <label className="label" htmlFor="setup-feed-artwork">
          Artwork URL (optional)
        </label>
        <input
          id="setup-feed-artwork"
          className="field"
          type="url"
          value={value("artwork_url")}
          onChange={(e) => set("artwork_url", e.target.value)}
        />
        {feed && <FeedArtwork feed={feed} />}
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="submit" className="btn-primary" disabled={!canSave}>
          {saveM.isPending ? "Saving..." : "Save feed"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </form>
  );
}
