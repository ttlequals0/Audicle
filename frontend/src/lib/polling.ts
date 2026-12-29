import { Book, SettingsPayload } from "./api";
import { useSettings } from "./settings";

const FALLBACK_POLL_MS = 5000;

/** Queue poll interval in ms from the QUEUE_POLL_INTERVAL_SECONDS setting. */
export function pollIntervalMs(settings: SettingsPayload | undefined): number {
  const seconds = Number(
    settings?.values.QUEUE_POLL_INTERVAL_SECONDS ??
      settings?.defaults.QUEUE_POLL_INTERVAL_SECONDS ??
      5
  );
  return Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : FALLBACK_POLL_MS;
}

export function useBookPollMs(): number {
  const settingsQ = useSettings();
  return pollIntervalMs(settingsQ.data);
}

export const isBookBusy = (b: Pick<Book, "counts">) =>
  b.counts.queued > 0 || b.counts.processing > 0;

export const isM4bBusy = (state: string | undefined) => state === "queued" || state === "building";
