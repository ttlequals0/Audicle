import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { SETUP_STATE_KEY } from "../../lib/setup";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

export default function FinishStep() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { refresh } = useAuth();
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
      <p className="text-sm text-mute">Setup is finished. Create your first episode on the Home page.</p>
      <p className="text-sm text-mute">
        Most podcast apps reject a feed that has no episodes. After the first episode is ready, add the feed to your podcast app from the Feed page.
      </p>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="button" className="btn-primary" disabled={completeM.isPending} onClick={() => completeM.mutate()}>
          {completeM.isPending ? "Opening..." : "Open Audicle"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </div>
  );
}
