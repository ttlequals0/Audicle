import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { CULVERT_KEY, useCulvert } from "../../lib/culvert";
import { useInvalidateFeedData } from "../../lib/feeds";
import { SETUP_STATE_KEY } from "../../lib/setup";
import CulvertDisclosure from "../CulvertDisclosure";
import CulvertStatusText from "../CulvertStatusText";
import EncryptionHint from "../EncryptionHint";
import StatusMessage, { useStatusMessage } from "../StatusMessage";

type Choice = "culvert" | "own_address" | "local_only";

const CHOICES: { id: Choice; label: string; detail: string }[] = [
  {
    id: "culvert",
    label: "Culvert relay",
    detail: "A relay gives each feed a public address with no domain or open port. Every feed then requires its key.",
  },
  { id: "own_address", label: "Your own address", detail: "You serve the feed from a domain or reverse proxy that you run." },
  { id: "local_only", label: "Local network only", detail: "This turns off Culvert. Restrict access to your local network in your firewall or reverse proxy." },
];

export default function FeedAccessStep({ cryptoReady }: { cryptoReady: boolean }) {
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
  const culvertQ = useCulvert({ poll: savedCulvert });
  const culvert = culvertQ.data;
  // The relay choice is its own confirmation: nothing is sent until Turn on Culvert and continue.
  const askingCulvert = choice === "culvert" && !culvert?.enabled;

  return (
    <fieldset className="space-y-3">
      <legend className="text-sm text-mute mb-2">Choose how podcast apps will reach your feed.</legend>
      {CHOICES.map((c) => {
        const blocked = c.id === "culvert" && !cryptoReady;
        const hintId = `feed-access-${c.id}-hint`;
        return (
          <div key={c.id} className="space-y-1">
            <label className={`card p-3 flex gap-3 items-start min-h-[44px] ${blocked ? "opacity-60" : "cursor-pointer"}`}>
              <input
                type="radio"
                name="feed-access"
                className="mt-1 w-4 h-4 shrink-0 accent-accent"
                checked={choice === c.id}
                disabled={blocked || saveM.isPending}
                aria-describedby={blocked ? hintId : undefined}
                onChange={() => {
                  setChoice(c.id);
                  status.clear();
                }}
              />
              <span className="min-w-0">
                <span className="block font-semibold">
                  {c.label}
                  {c.id === "culvert" && <span className="format-badge normal-case ml-2">Beta</span>}
                </span>
                <span className="block text-sm text-mute">{c.detail}</span>
              </span>
            </label>
            {blocked && (
              <p id={hintId} className="px-3 text-sm text-warning">
                Needs secret encryption. <EncryptionHint />
              </p>
            )}
          </div>
        );
      })}
      {askingCulvert && (
        <div className="space-y-3 p-3 border border-line rounded-md" role="group" aria-label="Turn on Culvert">
          {culvert ? (
            <CulvertDisclosure
              official={culvert.server_url === culvert.default_server_url}
              feedKeysOn={culvert.feed_auth_enabled}
            />
          ) : culvertQ.isError ? (
            <p className="text-sm text-danger" role="alert">Culvert settings could not be loaded.</p>
          ) : (
            <p className="text-sm text-mute">Loading...</p>
          )}
        </div>
      )}
      {savedCulvert && culvert?.enabled && (
        <div className="space-y-1" role="status" aria-label="Culvert connection">
          <CulvertStatusText data={culvert} />
        </div>
      )}
      <div className="flex items-center gap-3 flex-wrap">
        <button
          type="button"
          className="btn-primary"
          disabled={!choice || saveM.isPending || (askingCulvert && !culvert)}
          onClick={() => choice && saveM.mutate(choice)}
        >
          {saveM.isPending ? (askingCulvert ? "Turning on..." : "Saving...") : askingCulvert ? "Turn on Culvert and continue" : "Save choice"}
        </button>
        <StatusMessage msg={status.msg} />
      </div>
    </fieldset>
  );
}
