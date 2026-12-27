import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export type CulvertState =
  | "disabled"
  | "connecting"
  | "connected"
  | "reconnecting"
  | "offline"
  | "limited"
  | "address_lost"
  | "secret_rejected"
  | "in_use_elsewhere"
  | "version_not_supported"
  | "unknown";

export interface Culvert {
  enabled: boolean;
  server_url: string;
  default_server_url: string;
  identity_exists: boolean;
  crypto_ready: boolean;
  feed_auth_enabled: boolean;
  remote_base: string | null;
  status: {
    state: CulvertState;
    lastError: string | null;
    lastConnectedAt: string | null;
    addPage: boolean;
  };
}

// The server's error code for a server change that would replace an existing address.
export const RELAY_ADDRESS_EXISTS = "relay_address_exists";
export const CULVERT_KEY = ["culvert"] as const;
export const CULVERT_PATH = "/api/v1/culvert";
export const CULVERT_DOCS_URL = "https://github.com/ttlequals0/Audicle/blob/main/docs/culvert.md";
export const CULVERT_ACCEPTABLE_USE_URL = "https://github.com/ttlequals0/Culvert/blob/main/docs/acceptable-use.md";
export const CULVERT_PRIVACY_URL = "https://github.com/ttlequals0/Culvert/blob/main/docs/privacy.md";

export type PhonePlatform = "ios" | "android";

const isHttps = (url: string) => /^https:\/\//i.test(url);

// Apple Podcasts rewrites podcast:// to http, so an https address gets no iOS deep link.
export function isManualFollow(platform: PhonePlatform, remoteFeedUrl: string): boolean {
  return platform === "ios" && isHttps(remoteFeedUrl);
}

// The relay's add page reads the address from the fragment, which no server receives; https only.
export function addPageLink(remoteFeedUrl: string): string | null {
  if (!isHttps(remoteFeedUrl)) return null;
  try {
    return `${new URL(remoteFeedUrl).origin}/add#${remoteFeedUrl}`;
  } catch {
    return null;
  }
}

// pcast://https://host keeps https on Android; a bare pcast://host is fetched over http.
export function subscribeLink(platform: PhonePlatform, remoteFeedUrl: string): string {
  if (isManualFollow(platform, remoteFeedUrl)) return remoteFeedUrl;
  const scheme = platform === "ios" ? "podcast://" : "pcast://";
  return isHttps(remoteFeedUrl) ? scheme + remoteFeedUrl : scheme + remoteFeedUrl.replace(/^http:\/\//i, "");
}

export type Tone = "ok" | "warn" | "bad" | "neutral";

export interface StateText {
  label: string;
  tone: Tone;
  message: string;
}

export const STATE_TEXT: Record<Exclude<CulvertState, "disabled">, StateText> = {
  connected: {
    label: "Connected",
    tone: "ok",
    message: "The relay is serving your feeds. Podcast apps can use the remote addresses.",
  },
  connecting: {
    label: "Connecting",
    tone: "neutral",
    message: "Audicle is opening its connection to the relay. This takes a few seconds.",
  },
  reconnecting: {
    label: "Reconnecting",
    tone: "warn",
    message:
      "The connection dropped and Audicle is trying again. Remote feeds may fail until it is back. Act only if this lasts.",
  },
  offline: {
    label: "Offline",
    tone: "warn",
    message:
      "Audicle cannot reach the relay and keeps retrying. Check this server's internet connection and the relay server setting.",
  },
  limited: {
    label: "Limited",
    tone: "warn",
    message:
      "The relay is limiting this instance for now. Audicle waits and retries by itself. Remote feeds may be slow or refuse requests meanwhile.",
  },
  address_lost: {
    label: "Address lost",
    tone: "bad",
    message:
      "The relay no longer has this address, or the stored address cannot be used. Audicle will not create a new one for you.",
  },
  secret_rejected: {
    label: "Secret rejected",
    tone: "bad",
    message:
      "The relay refused this instance's secret. This usually means a database backup from before a reset was restored.",
  },
  in_use_elsewhere: {
    label: "In use by another instance",
    tone: "bad",
    message:
      "Another Audicle is connected with this address, for example a restored copy of this database. Turn Culvert off on the other one.",
  },
  version_not_supported: {
    label: "Relay version not supported",
    tone: "warn",
    message:
      "This Audicle and the relay no longer speak the same version, so Culvert is paused. Update Audicle. It checks again every hour.",
  },
  unknown: {
    label: "No status yet",
    tone: "neutral",
    message:
      "The background process has not reported lately. Wait a minute, then reload. If this stays, check the server log.",
  },
};

const ERROR_TEXT: Record<string, string> = {
  bad_url: "the relay server URL is not valid",
  expired: "the relay dropped the address after it went unused",
  replaced: "another connection took over the address",
  secret_rejected: "the relay refused the secret",
  limited: "the relay limited this instance",
  protocol: "the relay uses a different version",
  contract_mismatch: "the relay uses a different version",
  ready_timeout: "the relay did not answer in time",
  bad_ready: "the relay sent an unexpected reply",
  bad_request: "the relay refused the request",
  identity_partial: "the stored address is incomplete",
  identity_unreadable: "the stored address cannot be read",
};

// A short code from the server as a plain phrase; unknown codes are shown as they are.
export function lastErrorText(code: string): string {
  if (code in ERROR_TEXT) return ERROR_TEXT[code];
  if (code.startsWith("http_")) return `the relay answered with status ${code.slice(5)}`;
  if (code.startsWith("connect_")) return `the connection failed (${code.slice(8)})`;
  return code;
}

export function stateText(state: CulvertState): StateText | null {
  return state === "disabled" ? null : (STATE_TEXT[state] ?? STATE_TEXT.unknown);
}

const WATCHED: ReadonlySet<CulvertState> = new Set(["connecting", "reconnecting"]);

// Polls only while `poll` is set, Culvert is on, and the caller is mounted.
export function useCulvert({ poll = false, enabled = true }: { poll?: boolean; enabled?: boolean } = {}) {
  return useQuery({
    queryKey: CULVERT_KEY,
    queryFn: () => api<Culvert>(CULVERT_PATH),
    enabled,
    staleTime: 30_000,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!poll || !data?.enabled) return false;
      return WATCHED.has(data.status?.state) ? 3_000 : 15_000;
    },
  });
}
