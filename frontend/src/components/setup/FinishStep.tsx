import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { useFeeds } from "../../lib/feeds";
import { SETUP_STATE_KEY } from "../../lib/setup";
import FeedUrlActions from "../FeedUrlActions";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

export default function FinishStep() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { refresh } = useAuth();
  const feed = useFeeds().data?.find((f) => f.is_default);
  const status = useStatusMessage();

  const completeM = useMutation({
    mutationFn: () => api("/api/v1/setup/complete", { method: "POST" }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
      await refresh();
      navigate("/", { replace: true });
    },
    onError: status.fail("Could not finish setup"),
  });

  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">Add this feed URL to your podcast app.</p>
      {feed ? (
        <>
          <p className="text-sm break-all select-all">{feed.feed_url}</p>
          {feed.remote_feed_url && <p className="text-sm break-all select-all">{feed.remote_feed_url}</p>}
          <FeedUrlActions title={feed.title} url={feed.feed_url} remoteUrl={feed.remote_feed_url} />
        </>
      ) : (
        <p className="text-sm text-mute">Loading the feed URL...</p>
      )}
      <div className="flex items-center gap-3 flex-wrap">
        <button type="button" className="btn-primary" disabled={completeM.isPending} onClick={() => completeM.mutate()}>
          {completeM.isPending ? "Opening..." : "Open Audicle"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </div>
  );
}
