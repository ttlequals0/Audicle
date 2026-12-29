import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { errorMessage, useInvalidateFeedData } from "../lib/feeds";
import {
  CULVERT_DOCS_URL,
  CULVERT_KEY,
  CULVERT_PATH,
  CULVERT_RESET_PATH,
  CULVERT_ROTATE_PATH,
  RELAY_ADDRESS_EXISTS,
  Culvert,
  CulvertPutResult,
  Tone,
  isRotating,
  lastErrorText,
  rotationReasonText,
  stateText,
  useCulvert,
} from "../lib/culvert";
import { SECRET_ENCRYPTION_DOCS_URL } from "../lib/docs";
import { formatDateTime } from "../lib/format";
import { useSetupState } from "../lib/setup";
import { SYSTEM_STATUS_KEY } from "../lib/systemStatus";
import { WARNING_TONE } from "../lib/tones";
import CulvertDisclosure from "./CulvertDisclosure";
import { ConfirmModal } from "./Modal";
import { NOTICE_LINK } from "./noticeLink";
import Toggle from "./Toggle";

interface PutBody {
  enabled?: boolean;
  server_url?: string;
  confirm?: boolean;
}

const TAG_CLASS: Record<Tone, string> = {
  ok: "tag-done",
  warn: "tag-warn",
  bad: "tag-failed",
  neutral: "tag-cancelled",
};

function elapsed(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h > 0 ? (m > 0 ? `${h}h ${m}m` : `${h}h`) : `${m}m`;
}

function CryptoMissing() {
  const isMacApp = useSetupState().data?.is_mac_app === true;
  return (
    <p role="note" className={`rounded-md border p-3 text-sm ${WARNING_TONE}`}>
      {isMacApp ? (
        <>
          Secret encryption is not set up. Restart Audicle from the menu bar, or open Settings &gt; System &gt; Admin
          access to check encryption.{" "}
        </>
      ) : (
        <>
          Culvert needs secret encryption to store its address. Set{" "}
          <code className="font-mono">AUDICLE_MASTER_PASSPHRASE</code> in the container environment and restart
          Audicle, then come back here.{" "}
        </>
      )}
      <a href={SECRET_ENCRYPTION_DOCS_URL} target="_blank" rel="noreferrer" className={NOTICE_LINK}>
        How to set it up
      </a>
    </p>
  );
}

function StatusBlock({ data }: { data: Culvert }) {
  const { status } = data;
  const text = stateText(status.state);
  if (!text) return null;
  const notConnected = status.state !== "connected";
  return (
    <div className="space-y-2 rounded-md border border-line p-3" role="status" aria-label="Culvert connection">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`tag ${TAG_CLASS[text.tone]}`}>{text.label}</span>
        {status.lastConnectedAt && notConnected && (
          <span className="text-sm text-mute">Last connected {formatDateTime(status.lastConnectedAt)}</span>
        )}
      </div>
      <p className="text-sm">{text.message}</p>
      {status.lastError && notConnected && (
        <p className="text-sm text-mute">Last error: {lastErrorText(status.lastError)}.</p>
      )}
      {status.rotationPending && (
        <p className="text-sm text-mute">
          A secret rotation is waiting to be settled. Audicle finishes it the next time it connects.
        </p>
      )}
    </div>
  );
}

function RotationNote({ data }: { data: Culvert }) {
  const rotation = data.status.rotation;
  if (!rotation) return null;
  if (rotation.status !== "done") {
    return (
      <p role="status" className="text-sm text-mute">
        Rotating the secret...
      </p>
    );
  }
  const when = rotation.finishedAt ? formatDateTime(rotation.finishedAt) : "";
  if (rotation.outcome === "rotated") {
    return (
      <p role="status" className="text-sm text-accent">
        Secret rotated {when}.
      </p>
    );
  }
  if (rotation.outcome === "unknown") {
    return (
      <p role="status" className="text-sm text-warning">
        The relay may already hold the new secret. The next connection settles it.
      </p>
    );
  }
  const lead =
    rotation.outcome === "not_connected"
      ? "Not connected, so the secret was not changed."
      : "Could not rotate the secret. The old one is still in use.";
  return (
    <p role="alert" className="text-sm text-danger">
      {lead}
      {rotationReasonText(rotation.reason)}
    </p>
  );
}

function AddressExpiry({ expiresAt }: { expiresAt: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  const deadline = expiresAt ? Date.parse(expiresAt) : NaN;
  const minutes = Math.ceil((deadline - now) / 60_000);
  const days = Math.floor(minutes / 1440);
  const rest = minutes % 1440;
  const remaining = days > 0 ? `${days}d${rest > 0 ? ` ${elapsed(rest)}` : ""}` : elapsed(minutes);
  return (
    <p className="text-sm text-mute" data-testid="culvert-expiry">
      {!Number.isFinite(deadline)
        ? "Culvert is off. The expiry date is unknown. Turn it on to check whether your address still works."
        : minutes <= 0
          ? "Culvert is off. The recorded expiry date has passed. Turn it on to check whether your address still works."
          : `Culvert is off. The relay keeps your address until ${formatDateTime(expiresAt!)}. About ${remaining} remaining. Turn Culvert on before then to keep your remote URLs.`}
    </p>
  );
}

export default function CulvertSettings() {
  const qc = useQueryClient();
  const invalidateFeeds = useInvalidateFeedData();
  const q = useCulvert({ poll: true });
  const [confirmOn, setConfirmOn] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [urlDraft, setUrlDraft] = useState<string | null>(null);
  const [serverChange, setServerChange] = useState<string | null>(null);
  const [urlSaved, setUrlSaved] = useState(false);

  // Remote URLs, key-carrying local URLs and the system status all depend on this state.
  const changed = (next: Culvert) => {
    qc.setQueryData(CULVERT_KEY, next);
    invalidateFeeds();
    void qc.invalidateQueries({ queryKey: SYSTEM_STATUS_KEY });
  };

  const enable = useMutation({
    mutationFn: () => api<CulvertPutResult>(CULVERT_PATH, { method: "PUT", body: JSON.stringify({ enabled: true }) }),
    onSuccess: (d) => {
      changed(d);
      setConfirmOn(false);
    },
    onError: () => setConfirmOn(false),
  });
  const disable = useMutation({
    onMutate: () => enable.reset(),
    mutationFn: () => api<Culvert>(CULVERT_PATH, { method: "PUT", body: JSON.stringify({ enabled: false }) }),
    onSuccess: changed,
  });
  const saveUrl = useMutation({
    onMutate: () => enable.reset(),
    mutationFn: (body: PutBody) => api<Culvert>(CULVERT_PATH, { method: "PUT", body: JSON.stringify(body) }),
    onSuccess: (d) => {
      changed(d);
      setUrlDraft(null);
      setServerChange(null);
      setUrlSaved(true);
    },
    onError: (e, body) => {
      setUrlSaved(false);
      // The server knows about an address this page does not: ask, then resend with confirm.
      if (e instanceof ApiError && e.code === RELAY_ADDRESS_EXISTS && body.server_url && !body.confirm) {
        setServerChange(body.server_url);
      } else {
        setServerChange(null);
      }
    },
  });
  const reset = useMutation({
    onMutate: () => enable.reset(),
    mutationFn: () => api<Culvert>(CULVERT_RESET_PATH, { method: "POST" }),
    onSuccess: (d) => {
      changed(d);
      setConfirmReset(false);
    },
    onError: () => setConfirmReset(false),
  });
  const rotate = useMutation({
    onMutate: () => enable.reset(),
    mutationFn: () => api<Culvert>(CULVERT_ROTATE_PATH, { method: "POST" }),
    onSuccess: changed,
  });

  const data = q.data;
  if (q.isError) return <p className="text-sm text-danger" role="alert">Culvert settings could not be loaded.</p>;
  if (!data) return <p className="text-sm text-mute">Loading...</p>;

  const url = urlDraft ?? data.server_url;
  const unchanged = urlDraft === null || urlDraft.trim() === "" || urlDraft.trim() === data.server_url;
  const official = data.server_url === data.default_server_url;
  const blockedByCrypto = !data.crypto_ready && !data.enabled;
  const rotating = rotate.isPending || isRotating(data.status?.rotation);
  const backToDefault = serverChange === data.default_server_url;
  const toggleError = enable.isError
    ? errorMessage(enable.error, "Could not turn on Culvert.")
    : disable.isError
      ? errorMessage(disable.error, "Could not turn off Culvert.")
      : null;
  const urlError =
    saveUrl.isError && !serverChange ? errorMessage(saveUrl.error, "Could not save the relay server.") : null;

  const submitUrl = (target: string) => {
    setUrlSaved(false);
    saveUrl.reset();
    if (data.identity_exists && target !== data.server_url) setServerChange(target);
    else saveUrl.mutate({ server_url: target });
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
          className="text-sm text-accent hover:underline whitespace-nowrap inline-flex items-center min-h-11"
        >
          Culvert docs
        </a>
      </div>

      {blockedByCrypto && <CryptoMissing />}

      <div>
        <div className="flex items-center gap-3">
          <Toggle
            id="culvert-enabled"
            label="Use Culvert"
            checked={data.enabled}
            disabled={disable.isPending || enable.isPending || blockedByCrypto}
            onChange={(on) => (on ? setConfirmOn(true) : disable.mutate())}
          />
          <label className="text-sm font-medium" htmlFor="culvert-enabled">
            Use Culvert
          </label>
        </div>
        <p className="mt-2 text-sm text-mute">
          Turning it off keeps your address. Remote URLs stop working until you turn it back on.
        </p>
        {toggleError && (
          <p role="alert" className="mt-2 text-sm text-danger">
            {toggleError}
          </p>
        )}
        {enable.isSuccess && enable.data.feed_auth_turned_on && (
          <p role="status" className="mt-2 text-sm text-mute">
            Feed keys were turned on. Local feed URLs now include a key.
          </p>
        )}
      </div>

      {!data.enabled && data.identity_exists && <AddressExpiry expiresAt={data.status.expiresAt} />}

      {data.enabled && <StatusBlock data={data} />}

      <div className="pt-3 border-t border-line space-y-2">
        <label className="label" htmlFor="culvert-server">
          Relay server
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <input
            id="culvert-server"
            type="url"
            className="field w-full min-w-0 sm:w-auto sm:flex-1 sm:max-w-md"
            aria-invalid={!!urlError}
            aria-describedby={urlError ? "culvert-server-error culvert-server-help" : "culvert-server-help"}
            value={url}
            onChange={(e) => {
              setUrlSaved(false);
              enable.reset();
              saveUrl.reset();
              setUrlDraft(e.target.value);
            }}
          />
          <button
            type="button"
            className="btn-primary"
            disabled={saveUrl.isPending || unchanged}
            onClick={() => submitUrl(url.trim())}
          >
            {saveUrl.isPending && !serverChange ? "Saving..." : "Save server"}
          </button>
          <button
            type="button"
            className="btn-ghost"
            disabled={saveUrl.isPending || !data.crypto_ready || official}
            onClick={() => submitUrl(data.default_server_url)}
          >
            Reset to default
          </button>
          {urlSaved && urlDraft === null && (
            <span role="status" className="text-sm text-accent">
              Saved
            </span>
          )}
        </div>
        {urlError && (
          <p id="culvert-server-error" role="alert" className="text-sm text-danger">
            {urlError}
          </p>
        )}
        <p id="culvert-server-help" className="text-sm text-mute">
          Changing to a different relay server creates a new address, so every remote URL changes.
        </p>
      </div>

      {data.identity_exists && (
        <div className="pt-3 border-t border-line space-y-3">
          <h4 className="text-sm font-bold">Address</h4>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="btn-ghost btn-danger"
              disabled={reset.isPending}
              onClick={() => setConfirmReset(true)}
            >
              {reset.isPending ? "Resetting..." : "Reset address"}
            </button>
            {data.enabled && (
              <button
                type="button"
                className="btn-ghost"
                disabled={rotating || data.status.state !== "connected"}
                onClick={() => rotate.mutate()}
              >
                {rotating ? "Rotating secret..." : "Rotate secret"}
              </button>
            )}
          </div>
          <p className="text-sm text-mute">
            Reset address creates a new address and changes every remote URL. Rotate secret replaces the secret this
            server uses to prove it owns the address. Remote URLs stay the same.
          </p>
          {reset.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorMessage(reset.error, "Could not reset the address.")}
            </p>
          )}
          {rotate.isError && (
            <p role="alert" className="text-sm text-danger">
              {errorMessage(rotate.error, "Could not start a rotation.")}
            </p>
          )}
          {data.enabled && <RotationNote data={data} />}
        </div>
      )}

      {confirmOn && (
        <ConfirmModal
          title="Turn on Culvert?"
          confirmLabel="Turn on Culvert"
          busyLabel="Turning on..."
          destructive={false}
          pending={enable.isPending}
          onCancel={() => setConfirmOn(false)}
          onConfirm={() => enable.mutate()}
        >
          <CulvertDisclosure official={official} feedKeysOn={data.feed_auth_enabled} />
        </ConfirmModal>
      )}
      {confirmReset && (
        <ConfirmModal
          title="Reset the Culvert address?"
          confirmLabel="Reset address"
          busyLabel="Resetting..."
          pending={reset.isPending}
          onCancel={() => setConfirmReset(false)}
          onConfirm={() => reset.mutate()}
        >
          <p>
            Every remote feed URL changes. Podcast apps that use a remote URL stop updating until you add the feeds
            again.
          </p>
          <p>Local feed URLs do not change.</p>
        </ConfirmModal>
      )}
      {serverChange && (
        <ConfirmModal
          title={backToDefault ? "Reset the relay server to the default?" : "Change the relay server?"}
          confirmLabel={backToDefault ? "Reset server" : "Change server"}
          busyLabel="Saving..."
          pending={saveUrl.isPending}
          onCancel={() => {
            setServerChange(null);
            saveUrl.reset();
          }}
          onConfirm={() => saveUrl.mutate({ server_url: serverChange, confirm: true })}
        >
          <p>
            {backToDefault
              ? "The default relay server needs a new address, so every remote feed URL changes."
              : "A different relay server needs a new address, so every remote feed URL changes."}{" "}
            Podcast apps that use a remote URL stop updating until you add the feeds again.
          </p>
          <p>The old server forgets the old address on its own.</p>
        </ConfirmModal>
      )}
    </div>
  );
}
