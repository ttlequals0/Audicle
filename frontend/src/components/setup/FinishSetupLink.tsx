import { useState } from "react";
import { Link } from "react-router-dom";
import { useSetupState } from "../../lib/setup";

export default function FinishSetupLink() {
  const { data } = useSetupState();
  const [dismissed, setDismissed] = useState(false);
  if (!data || data.complete || dismissed) return null;
  return (
    <div className="card p-3 mb-4 flex items-center justify-between gap-3 flex-wrap">
      <Link to="/setup" className="text-accent underline min-h-[44px] inline-flex items-center">
        Finish setup
      </Link>
      <button type="button" className="btn-ghost" onClick={() => setDismissed(true)}>
        Dismiss
      </button>
    </div>
  );
}
