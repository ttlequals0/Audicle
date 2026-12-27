import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { CULVERT_KEY, useCulvert } from "../../lib/culvert";
import { useInvalidateFeedData } from "../../lib/feeds";
import { SETUP_STATE_KEY } from "../../lib/setup";
import CulvertStatusText from "../CulvertStatusText";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

type Choice = "culvert" | "own_address" | "local_only";

const CHOICES: { id: Choice; label: string; detail: string }[] = [
  {
    id: "culvert",
    label: "Culvert relay",
    detail: "A relay gives each feed a public address with no domain or open port. Every feed then requires its key.",
  },
  { id: "own_address", label: "Your own address", detail: "You serve the feed from a domain or reverse proxy that you run." },
  { id: "local_only", label: "Local network only", detail: "Only devices on your own network can reach the feed." },
];

export default function FeedAccessStep() {
  const qc = useQueryClient();
  const [choice, setChoice] = useState<Choice | null>(null);
  const status = useStatusMessage();
  const invalidateFeeds = useInvalidateFeedData();

  const saveM = useMutation({
    mutationFn: (c: Choice) =>
      api("/api/v1/setup/feed-access", { method: "PUT", body: JSON.stringify({ choice: c }) }),
    onSuccess: () => {
      status.succeed("Saved");
      qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
    },
    onError: status.fail("Save failed"),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: CULVERT_KEY });
      invalidateFeeds();
    },
  });

  const savedCulvert = saveM.isSuccess && saveM.variables === "culvert";
  const culvert = useCulvert({ poll: savedCulvert, enabled: savedCulvert }).data;

  return (
    <fieldset className="space-y-3">
      <legend className="text-sm text-mute mb-2">Choose how podcast apps will reach your feed.</legend>
      {CHOICES.map((c) => (
        <label key={c.id} className="card p-3 flex gap-3 items-start cursor-pointer min-h-[44px]">
          <input
            type="radio"
            name="feed-access"
            className="mt-1"
            checked={choice === c.id}
            onChange={() => {
              setChoice(c.id);
              status.clear();
            }}
          />
          <span>
            <span className="block font-semibold">{c.label}</span>
            <span className="block text-sm text-mute">{c.detail}</span>
          </span>
        </label>
      ))}
      {savedCulvert && culvert?.enabled && (
        <div className="space-y-1" role="status" aria-label="Culvert connection">
          <CulvertStatusText data={culvert} />
        </div>
      )}
      <div className="flex items-center gap-3 flex-wrap">
        <button
          type="button"
          className="btn-primary"
          disabled={!choice || saveM.isPending}
          onClick={() => choice && saveM.mutate(choice)}
        >
          {saveM.isPending ? "Saving..." : "Save choice"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </fieldset>
  );
}
