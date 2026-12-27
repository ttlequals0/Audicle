import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useInvalidateFeedData } from "../lib/feeds";
import {
  CULVERT_DOCS_URL,
  CULVERT_KEY,
  CULVERT_PATH,
  SECRET_ENCRYPTION_DOCS_URL,
  Culvert,
  Tone,
  lastErrorText,
  stateText,
  useCulvert,
} from "../lib/culvert";
import { useCopy } from "../lib/useCopy";
import CulvertDisclosure from "./CulvertDisclosure";
import StatusMessage, { useStatusMessage } from "./StatusMessage";
import Toggle from "./Toggle";

const TONE_CLASS: Record<Tone, string> = {
  ok: "text-accent",
  warn: "text-warning",
  bad: "text-danger",
  neutral: "text-mute",
};

interface PutBody {
  enabled?: boolean;
  server_url?: string;
  confirm?: boolean;
}

export default function CulvertSettings() {
  const qc = useQueryClient();
  const invalidateFeeds = useInvalidateFeedData();
  const q = useCulvert({ poll: true });
  const status = useStatusMessage();
  const addressCopy = useCopy();
  const [confirmOn, setConfirmOn] = useState(false);
  const [urlDraft, setUrlDraft] = useState<string | null>(null);
  const [confirmMove, setConfirmMove] = useState(false);

  const putM = useMutation({
    mutationFn: (body: PutBody) => api<Culvert>(CULVERT_PATH, { method: "PUT", body: JSON.stringify(body) }),
    onSuccess: (d) => {
      qc.setQueryData(CULVERT_KEY, d);
      invalidateFeeds();
      setConfirmOn(false);
      setConfirmMove(false);
      setUrlDraft(null);
    },
    onError: (e, body) => {
      setConfirmOn(false);
      // The server knows about an address this page does not: warn, then resend with confirm.
      // Other 409s, such as missing encryption, show their own message.
      if (e instanceof ApiError && e.status === 409 && body.server_url && !body.confirm && e.reason?.startsWith("A different relay server")) {
        setConfirmMove(true);
        return;
      }
      status.fail("Could not save the Culvert settings")(e);
    },
  });

  const data = q.data;
  if (q.isError) return <p className="text-sm text-danger" role="alert">Culvert settings could not be loaded.</p>;
  if (!data) return <p className="text-sm text-mute">Loading...</p>;

  const url = urlDraft ?? data.server_url;
  const changed = urlDraft !== null && urlDraft.trim() !== data.server_url;
  const official = data.server_url === data.default_server_url;
  const text = data.enabled ? stateText(data.status.state) : null;
  const blockedByCrypto = !data.crypto_ready && !data.enabled;
  const showError = data.enabled && data.status.lastError && data.status.state !== "connected";

  const save = (body: PutBody) => {
    status.clear();
    putM.mutate(body);
  };
  const saveUrl = () => {
    if (data.identity_exists) {
      status.clear();
      setConfirmMove(true);
    } else {
      save({ server_url: url.trim() });
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="text-sm text-mute max-w-prose">
          Culvert gives each feed a public address that podcast apps can use from anywhere. It goes through a relay, so
          this server needs no open port.
        </p>
        <a
          href={CULVERT_DOCS_URL}
          target="_blank"
          rel="noreferrer"
          className="text-sm text-accent hover:underline whitespace-nowrap"
        >
          Culvert docs
        </a>
      </div>

      {!data.crypto_ready && (
        <p className="text-sm text-warning" role="alert">
          Culvert needs secret encryption to store its address. Set{" "}
          <code className="font-mono">AUDICLE_MASTER_PASSPHRASE</code> in the environment and restart Audicle.{" "}
          <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className="underline hover:no-underline">
            How to set it up
          </a>
        </p>
      )}

      <div className="flex items-center justify-between gap-3 py-1">
        <label className="label mb-0" htmlFor="culvert-enabled">
          Use Culvert
        </label>
        <Toggle
          id="culvert-enabled"
          label="Use Culvert"
          checked={data.enabled}
          disabled={putM.isPending || blockedByCrypto}
          onChange={(on) => {
            status.clear();
            if (on) setConfirmOn(true);
            else save({ enabled: false });
          }}
        />
      </div>

      {confirmOn && !data.enabled && (
        <div className="space-y-3 p-3 border border-line rounded-md" role="group" aria-label="Turn on Culvert">
          <h4 className="text-sm font-bold">Turn on Culvert?</h4>
          <CulvertDisclosure official={official} feedKeysOn={data.feed_auth_enabled} />
          <div className="flex flex-wrap gap-2">
            <button type="button" className="btn-primary" disabled={putM.isPending || !data.crypto_ready} onClick={() => save({ enabled: true })}>
              {putM.isPending ? "Turning on..." : "Turn on Culvert"}
            </button>
            <button type="button" className="btn-ghost" onClick={() => setConfirmOn(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {data.enabled && (
        <div className="space-y-2" role="status" aria-label="Culvert connection">
          {text && (
            <>
              <p className={`text-sm font-bold ${TONE_CLASS[text.tone]}`}>{text.label}</p>
              <p className="text-sm text-mute">{text.message}</p>
            </>
          )}
          {showError && <p className="text-sm text-mute">Last error: {lastErrorText(data.status.lastError!)}.</p>}
          {data.remote_base && (
            <div className="space-y-1">
              <p className="text-xs text-mute">Public address</p>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs flex-1 min-w-0 break-all" data-testid="culvert-address">
                  {data.remote_base}
                </span>
                <button type="button" className="btn-ghost" onClick={() => addressCopy.copy(data.remote_base!)}>
                  {addressCopy.copied ? "Copied" : "Copy address"}
                </button>
              </div>
              {addressCopy.failed && (
                <p className="text-sm text-danger" role="alert">
                  Could not copy the address.
                </p>
              )}
            </div>
          )}
        </div>
      )}

      <div className="space-y-2 pt-2 border-t border-line">
        <label className="label" htmlFor="culvert-server">
          Relay server
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            id="culvert-server"
            type="url"
            className="field flex-1 min-w-0"
            value={url}
            onChange={(e) => {
              status.clearFailure();
              setConfirmMove(false);
              setUrlDraft(e.target.value);
            }}
          />
          <button type="button" className="btn-ghost" disabled={!changed || putM.isPending} onClick={saveUrl}>
            Save server
          </button>
        </div>
        <p className="text-sm text-mute">
          Changing to a different relay server creates a new address, so every remote feed URL changes.
        </p>
        {confirmMove && (
          <div className="space-y-2 p-3 border border-line rounded-md" role="alert">
            <p className="text-sm text-danger">
              A different relay server needs a new address, so every remote feed URL changes. Podcast apps that use a
              remote URL stop updating until you add the feeds again.
            </p>
            <p className="text-sm text-mute">The old server forgets the old address on its own.</p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="btn-ghost btn-danger"
                disabled={putM.isPending}
                onClick={() => save({ server_url: url.trim(), confirm: true })}
              >
                {putM.isPending ? "Saving..." : "Change server"}
              </button>
              <button type="button" className="btn-ghost" onClick={() => setConfirmMove(false)}>
                Cancel
              </button>
            </div>
          </div>
        )}
      </div>

      <StatusMessage msg={status.msg} as="p" />
    </div>
  );
}
