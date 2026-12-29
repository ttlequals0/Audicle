import { useQuery } from "@tanstack/react-query";
import { api, SettingsPayload, VoiceSlot } from "./api";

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

// Index into SETUP_STEP_IDS of the first undone step; SETUP_STEP_IDS.length means all done.
export function firstUndoneIndex(s: SetupState): number {
  const i = SETUP_STEP_IDS.findIndex((id) => !s.steps[id]);
  return i === -1 ? SETUP_STEP_IDS.length : i;
}

export function useVoiceSlots() {
  return useQuery({
    queryKey: ["voice-slots"],
    queryFn: () => api<VoiceSlot[]>("/api/v1/reference/slots"),
    staleTime: 60_000,
  });
}

// Same key and fetcher as Home, so the settings request is shared.
function useRemoteSpeechBackend(): boolean {
  const q = useQuery({
    queryKey: ["settings"],
    queryFn: () => api<SettingsPayload>("/api/v1/settings"),
    staleTime: 60_000,
  });
  return (q.data?.values?.TTS_BACKEND ?? q.data?.defaults?.TTS_BACKEND) === "openai-api";
}

// The voice step needs a clip and a name, unless a remote backend supplies its own voices.
export function useVoiceStepStatus(serverDone: boolean) {
  const remote = useRemoteSpeechBackend();
  const slots = useVoiceSlots().data ?? [];
  const hasClip = slots.some((s) => s.filled);
  const hasName = slots.some((s) => s.filled && !!s.label?.trim());
  return {
    done: serverDone && (remote || hasName),
    needsName: !remote && hasClip && !hasName,
  };
}
