import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { SETUP_STATE_KEY } from "../../lib/setup";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

// Skipping marks setup complete on the server, so the link stays gone after a reload.
export default function FinishSetupLink() {
  const { status, refresh } = useAuth();
  const qc = useQueryClient();
  const [dismissed, setDismissed] = useState(false);
  const msg = useStatusMessage();
  const skipM = useMutation({
    mutationFn: () => api("/api/v1/setup/complete", { method: "POST" }),
    onSuccess: () => {
      setDismissed(true);
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
      refresh();
    },
    onError: msg.fail("Could not skip setup"),
  });
  if (!status || status.setup_complete !== false || dismissed) return null;
  return (
    <div className="card px-4 py-3 flex items-center justify-between gap-3 flex-wrap">
      <div className="flex items-center gap-3 flex-wrap">
        <span className="text-sm text-dim">Setup is not complete.</span>
        <Link to="/setup" className="text-sm text-accent underline min-h-[44px] inline-flex items-center">
          Finish setup
        </Link>
      </div>
      <StatusMessage msg={msg.msg} />
      <button type="button" className="btn-ghost" disabled={skipM.isPending} onClick={() => skipM.mutate()}>
        Skip setup
      </button>
    </div>
  );
}
