/**
 * Thin fetch wrapper that carries the CSRF token from the
 * `audicle_csrf` cookie on every mutating request.
 *
 * Authentication state lives in HTTP-only cookies (`audicle_session`),
 * managed by Starlette's SessionMiddleware. The CSRF cookie is
 * intentionally NOT HTTP-only so this helper can read it and echo it
 * into the `X-CSRF-Token` header per the double-submit pattern.
 */

const CSRF_COOKIE = "audicle_csrf";

export function readCsrf(): string | null {
  const prefix = `${CSRF_COOKIE}=`;
  for (const piece of document.cookie.split(";")) {
    const trimmed = piece.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

type ApiOptions = Omit<RequestInit, "headers"> & {
  headers?: Record<string, string>;
};

export async function api<T = unknown>(
  path: string,
  options: ApiOptions = {}
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers ?? {}),
  };
  const method = (options.method ?? "GET").toUpperCase();
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = readCsrf();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }
  const response = await fetch(path, {
    ...options,
    method,
    headers,
    credentials: "include",
  });
  return parseResponse<T>(response);
}

/**
 * GET a list endpoint that reports its unpaged size in `X-Total-Count`.
 * Returns the page plus that total so a caller can compute page numbers.
 * The UI is served same-origin by the app container and the backend installs
 * no CORS middleware, so the header is readable without `expose_headers`.
 */
export async function apiList<T = unknown>(
  path: string
): Promise<{ items: T[]; total: number }> {
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    credentials: "include",
  });
  const items = await parseResponse<T[]>(response);
  // Checked against null before Number(): Number(null) is 0, which would report
  // a full feed as empty whenever the header is missing.
  const raw = response.headers.get("X-Total-Count");
  const parsed = raw === null ? NaN : Number(raw);
  return { items, total: Number.isFinite(parsed) ? parsed : items.length };
}

/** Shared response handling: throw ApiError on non-2xx, else parse JSON/text. */
async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail: unknown = await response.text();
    try {
      detail = JSON.parse(detail as string);
    } catch {
      /* keep text */
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  const ct = response.headers.get("Content-Type") ?? "";
  if (ct.includes("application/json")) {
    return (await response.json()) as T;
  }
  return (await response.text()) as T;
}

/**
 * POST a multipart FormData body with the CSRF header attached. The browser sets
 * the multipart Content-Type (with boundary) itself, so we must NOT set it here.
 */
export async function postForm<T = unknown>(path: string, fd: FormData): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const csrf = readCsrf();
  if (csrf) {
    headers["X-CSRF-Token"] = csrf;
  }
  const response = await fetch(path, {
    method: "POST",
    body: fd,
    headers,
    credentials: "include",
  });
  return parseResponse<T>(response);
}

// The server's own explanation from either error body shape ({error, status} or
// {detail}) or a plain-text body; an HTML error page carries none.
function reasonFrom(detail: unknown): string | null {
  if (typeof detail === "string") return detail && !detail.startsWith("<") ? detail : null;
  if (detail && typeof detail === "object") {
    const body = detail as { error?: unknown; detail?: unknown };
    if (typeof body.error === "string" && body.error) return body.error;
    if (typeof body.detail === "string" && body.detail) return body.detail;
  }
  return null;
}

// The machine-readable error code the server puts in `details.code`, if any.
function codeFrom(detail: unknown): string | null {
  const details = detail && typeof detail === "object" ? (detail as { details?: unknown }).details : null;
  const code = details && typeof details === "object" ? (details as { code?: unknown }).code : null;
  return typeof code === "string" && code ? code : null;
}

// A 409 for a URL already published in another feed is {detail, feed}.
function conflictFeedFrom(status: number, detail: unknown): FeedRef | undefined {
  if (status !== 409 || !detail || typeof detail !== "object") return undefined;
  const feed = (detail as { feed?: FeedRef }).feed;
  return feed && typeof feed.title === "string" ? feed : undefined;
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  /** The server's explanation, or null when the body carried none (`message` is then `HTTP <status>`). */
  reason: string | null;
  /** The server's machine-readable code (`details.code`), or null; branch on this, never on `reason`. */
  code: string | null;
  /** The feed that already owns the URL, on a feed-conflict 409. */
  conflictFeed?: FeedRef;
  constructor(status: number, detail: unknown) {
    const reason = reasonFrom(detail);
    super(reason ?? `HTTP ${status}`);
    this.status = status;
    this.detail = detail;
    this.reason = reason;
    this.code = codeFrom(detail);
    this.conflictFeed = conflictFeedFrom(status, detail);
  }
}

export interface VoiceSlot {
  slot: number;
  filled: boolean;
  label: string | null;
  duration_secs: number | null;
}

export interface AuthStatus {
  password_set: boolean;
  authenticated: boolean;
  csrf_token: string | null;
  setup_complete?: boolean;
  // A fresh install the app sends to /setup, so the shell never fetches /setup/state.
  setup_needed?: boolean;
  setup_token_required?: boolean;
  is_mac_app?: boolean;
}

export interface LlmModel {
  id: string;
  name: string;
}

export interface LlmModelsResponse {
  provider: string;
  models: LlmModel[];
}

export interface LlmConnectionTestResponse {
  ok: boolean;
  reachable: boolean;
  status: number | null;
  detail: string;
}

export interface FeedRef {
  id: string;
  slug: string;
  title: string;
}

export type ArtworkSource = "upload" | "url" | "default_feed_upload" | "default_feed_url" | "builtin";

export interface Feed {
  id: string;
  slug: string;
  is_default: boolean;
  title: string;
  description: string;
  author: string;
  email: string;
  language: string;
  category: string;
  artwork_url: string;
  // This feed has its own uploaded image.
  artwork_uploaded: boolean;
  artwork_source: ArtworkSource;
  // The image in use, for the admin preview.
  artwork_image_url: string;
  explicit: boolean;
  auth_enabled: boolean;
  retention_days: number;
  // Names of fields following the default feed; always empty for the default.
  inherited: string[];
  episode_count: number;
  // Subscribe URL; carries the key when auth is on.
  feed_url: string;
  // Address through Culvert; null unless Culvert is on and connected.
  remote_feed_url: string | null;
  created_at: string;
}

// A field sent as null returns to inherit; an absent field is unchanged.
export type FeedPatch = Partial<{
  title: string;
  description: string | null;
  author: string | null;
  email: string | null;
  language: string | null;
  category: string | null;
  artwork_url: string | null;
  explicit: boolean | null;
  auth_enabled: boolean | null;
  retention_days: number | null;
}>;

export interface FeedRule {
  host: string;
  feed: FeedRef;
}

export interface MoveEpisodeResponse {
  id: string;
  feed: FeedRef;
  moved_episode_ids: string[];
}

export interface Episode {
  id: string;
  title: string | null;
  author: string | null;
  original_url: string;
  audio_path: string | null;
  audio_size_bytes: number | null;
  duration_secs: number | null;
  pub_date: string;
  updated_at: string;
  // Links to load as returned: they carry the feed key when the feed has keys on.
  audio_url: string;
  artwork_url: string;
  transcript_url: string;
  chapters_url: string | null;
  text_url: string | null;
  // Source provenance (0.30.0). 'upload' episodes have a synthetic upload:// URL
  // and render the filename instead of a hyperlink; reprocess routes differently.
  source_type: "url" | "upload";
  source_filename: string | null;
  // Which reference voice narrated the episode (0.31.x); null for older episodes.
  voice_label: string | null;
  // Set for book-chapter episodes; null otherwise.
  book_id: string | null;
  feed: FeedRef | null;
}

export type JobStatus = "staging" | "queued" | "processing" | "done" | "failed" | "cancelled";

export interface JobRow {
  id: string;
  url: string;
  episode_id: string;
  status: JobStatus;
  stage: string | null;
  error: string | null;
  progress_current: number | null;
  progress_total: number | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  // 0.31.0: uploaded filename (upload jobs only) + whether this run was a reprocess.
  source_filename: string | null;
  // Chapter index for a chapter-split book job, else null.
  chapter: number | null;
  reprocess: boolean;
  feed: FeedRef | null;
}

export interface SettingsPayload {
  allowlist: string[];
  values: Record<string, unknown>;
  defaults: Record<string, unknown>;
  // Public feed URL, slug-derived from FEED_TITLE by the backend.
  feed_url: string;
  encryption: SecretEncryption;
}

export interface SecretEncryption {
  crypto_ready: boolean;
  key_source: "env" | "generated" | "none";
  plaintext_secrets: number;
  unreadable_secrets: number;
  key_acknowledged: boolean;
}

export interface SidecarSettingsState {
  available: boolean;
  values: Record<string, unknown>;
  defaults: Record<string, unknown>;
  pending: boolean;
  // Why the service secret is not sent to this sidecar; null when it is.
  secret_note: string | null;
}

export interface SidecarSettingsPayload {
  render: SidecarSettingsState;
  tts_wrapper: SidecarSettingsState;
}

export interface FeedAuthStatus {
  enabled: boolean;
  // Returned in the clear; null until a key is generated on first enable.
  key: string | null;
  // Ready-to-copy keyed feed URL; null when disabled or no key yet.
  keyed_feed_url: string | null;
}

export interface HealthLive {
  ok: boolean;
  version: string;
  uptime_seconds: number;
  base_url: string;
}

export type ChapterStatus =
  | "not_queued"
  | "queued"
  | "processing"
  | "done"
  | "failed"
  | "cancelled"
  | "removed";

export interface BookChapter {
  index: number;
  title: string;
  word_count: number;
  default_selected: boolean;
  selectable: boolean;
  short: boolean;
  requested: boolean;
  status: ChapterStatus;
  episode_id: string;
}

export type M4bState = "none" | "queued" | "building" | "ready" | "failed";

export interface M4bStatus {
  state: M4bState;
  stale: boolean;
  chapters_included: number;
  chapters_total: number;
  skipped: { index: number; title: string; reason: string }[];
  size_bytes: number | null;
  duration_secs: number | null;
  bitrate_kbps: number | null;
  built_at: string | null;
  error: string | null;
  download_available: boolean;
}

export interface Book {
  book_id: string;
  title: string;
  author: string | null;
  filename: string;
  format: string;
  season_number: number;
  has_cover: boolean;
  voice_id: string | null;
  created_at: string;
  counts: Record<string, number>;
  can_resume: boolean;
  chapters: BookChapter[];
  queued: number[];
  skipped: number[];
  feed: FeedRef | null;
  m4b_state: M4bState;
  m4b_stale: boolean;
  m4b_download_available: boolean;
}
