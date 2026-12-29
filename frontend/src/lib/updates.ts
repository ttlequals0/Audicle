import { api, ApiError } from "./api";

export const UPDATE_STATUS_KEY = ["update-status"] as const;
export const UPDATE_SETTINGS_KEY = ["update-check-settings"] as const;
export const UPDATE_STALE_MS = 6 * 60 * 60 * 1000;

export type UpdateChannel = "stable" | "edge";

export interface ReleaseInfo {
  version: string;
  release_date: string | null;
  url: string | null;
  notes: string;
}

export interface UpdateStatus {
  current: { version: string; release_date?: string | null };
  stable: ReleaseInfo | null;
  edge: ReleaseInfo | null;
  channel: UpdateChannel;
  update_available: boolean;
  // The update-check setting; off means the answer is cached data only.
  enabled: boolean;
  mac_download_url?: string | null;
}

export interface UpdateCheckSettings {
  enabled: boolean;
  channel: UpdateChannel;
}

export function fetchUpdateStatus(refresh = false): Promise<UpdateStatus> {
  return api<UpdateStatus>(`/api/v1/system/updates${refresh ? "?refresh=true" : ""}`);
}

export function fetchUpdateSettings(): Promise<UpdateCheckSettings> {
  return api<UpdateCheckSettings>("/api/v1/settings/update-check");
}

export function saveUpdateSettings(patch: Partial<UpdateCheckSettings>): Promise<UpdateCheckSettings> {
  return api<UpdateCheckSettings>("/api/v1/settings/update-check", {
    method: "PUT",
    body: JSON.stringify(patch),
  });
}

// The release the selected channel points at.
export function targetRelease(status: UpdateStatus): ReleaseInfo | null {
  return status.channel === "stable" ? status.stable : status.edge;
}

// The server's own reason when it gave one, else the fallback line.
export function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError && e.reason ? e.reason : fallback;
}
