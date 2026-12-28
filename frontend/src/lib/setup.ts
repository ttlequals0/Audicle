import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export const SETUP_STATE_KEY = ["setup-state"] as const;

export type SetupStepId = "password" | "ai_provider" | "voice" | "feed" | "feed_access";

export const SETUP_STEP_IDS: SetupStepId[] = ["password", "ai_provider", "voice", "feed", "feed_access"];

export interface SetupState {
  complete: boolean;
  password_set: boolean;
  token_required: boolean;
  steps: Record<SetupStepId, boolean>;
  is_mac_app: boolean;
  crypto_ready: boolean;
  key_source: "env" | "generated" | "none";
  key_acknowledged: boolean;
}

export function useSetupState(enabled = true) {
  return useQuery({
    queryKey: SETUP_STATE_KEY,
    queryFn: () => api<SetupState>("/api/v1/setup/state"),
    enabled,
    staleTime: 30_000,
  });
}

// Only a fresh install is sent to /setup. An open-mode install that is already
// configured (provider, voice or feed done) is left alone.
export function needsSetup(s: SetupState): boolean {
  return !s.complete && !s.password_set && !s.steps.ai_provider && !s.steps.voice && !s.steps.feed;
}

// Index into SETUP_STEP_IDS of the first undone step; SETUP_STEP_IDS.length means all done.
export function firstUndoneIndex(s: SetupState): number {
  const i = SETUP_STEP_IDS.findIndex((id) => !s.steps[id]);
  return i === -1 ? SETUP_STEP_IDS.length : i;
}
