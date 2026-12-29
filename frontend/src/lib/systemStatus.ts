import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { formatTimeAgo } from "./format";
import { CulvertState, stateText, Tone } from "./culvert";

interface LastLlmCall {
  at: string;
  outcome: "success" | "failure";
  provider: string | null;
  model: string | null;
  error_class: string | null;
}

interface LastTtsJob {
  at: string;
  outcome: "success" | "failure";
  error_class: string | null;
}

export interface SystemStatus {
  version: string;
  uptime_seconds: number;
  llm: {
    configured: boolean;
    provider: string | null;
    model: string | null;
    last_call: LastLlmCall | null;
  };
  tts: {
    backend: "wrapper" | "api";
    configured: boolean;
    available: boolean | null;
    degraded: boolean;
    probed: boolean;
    detail: string | null;
    model_loaded: boolean | null;
    reference_loaded: boolean | null;
    device: string | null;
    checked_at: string | null;
    last_job: LastTtsJob | null;
  };
  culvert: {
    enabled: boolean;
    status: { state: CulvertState } | null;
  };
}

export const SYSTEM_STATUS_KEY = ["system-status"] as const;
const SYSTEM_STATUS_PATH = "/api/v1/system/status";
const POLL_MS = 30_000;
// Until the first probe lands the TTS row has nothing to show, so look again soon.
const UNPROBED_POLL_MS = 3_000;

export function fetchSystemStatus(probe = false): Promise<SystemStatus> {
  return api<SystemStatus>(probe ? `${SYSTEM_STATUS_PATH}?probe=1` : SYSTEM_STATUS_PATH);
}

// Not polled while the tab is hidden (React Query's default for refetchInterval).
export function useSystemStatus() {
  return useQuery({
    queryKey: SYSTEM_STATUS_KEY,
    queryFn: () => fetchSystemStatus(),
    staleTime: POLL_MS,
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && data.tts.configured && !data.tts.probed ? UNPROBED_POLL_MS : POLL_MS;
    },
  });
}

export type Health = "healthy" | "warning" | "critical";
export type RowTone = Health | "neutral";
export type Rollup = Health | "checking";

const PROVIDER_LABELS: Record<string, string> = {
  "openai-compatible": "OpenAI-compatible",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
  ollama: "Ollama",
};

// Labels for the two speech backends.
const TTS_BACKEND_LABELS: Record<SystemStatus["tts"]["backend"], string> = {
  wrapper: "Built-in voice engine",
  api: "Speech API",
};

const CULVERT_TONE: Partial<Record<Tone, Health>> = { ok: "healthy", warn: "warning", bad: "critical" };

// A failed last call is the newest word on the provider. No circuit breaker here.
export function llmHealth(llm: SystemStatus["llm"]): RowTone {
  if (!llm.configured || !llm.last_call) return "neutral";
  return llm.last_call.outcome === "failure" ? "warning" : "healthy";
}

export function ttsHealth(tts: SystemStatus["tts"]): RowTone {
  if (tts.available === null) return "neutral";
  if (!tts.available) return "critical";
  if (tts.degraded || tts.last_job?.outcome === "failure") return "warning";
  return "healthy";
}

export function culvertHealth(c: SystemStatus["culvert"]): RowTone {
  if (!c.enabled || !c.status || c.status.state === "disabled") return "neutral";
  const text = stateText(c.status.state);
  return (text && CULVERT_TONE[text.tone]) ?? "neutral";
}

// A passing reconnect is not a problem.
function culvertProblem(c: SystemStatus["culvert"]): boolean {
  const health = culvertHealth(c);
  return (health === "warning" || health === "critical") && c.status?.state !== "reconnecting";
}

export function rollupHealth(status: SystemStatus): Rollup {
  if (status.tts.available === false) return "critical";
  if (
    llmHealth(status.llm) === "warning" ||
    ttsHealth(status.tts) === "warning" ||
    culvertProblem(status.culvert)
  ) {
    return "warning";
  }
  return status.tts.available === null ? "checking" : "healthy";
}

export function llmDetail(llm: SystemStatus["llm"], now?: number): string {
  if (!llm.configured) return "not configured";
  const name = (llm.provider && PROVIDER_LABELS[llm.provider]) ?? llm.provider ?? "Unknown provider";
  const parts = [llm.model ? `${name}, ${llm.model}` : name];
  const call = llm.last_call;
  if (!call) parts.push("no calls yet");
  else if (call.outcome === "success") parts.push(`last call succeeded ${formatTimeAgo(call.at, now)}`);
  else {
    const cls = call.error_class ? ` (${call.error_class})` : "";
    parts.push(`last call failed ${formatTimeAgo(call.at, now)}${cls}`);
  }
  return parts.join(", ");
}

export function ttsDetail(tts: SystemStatus["tts"], now?: number): string {
  const label = TTS_BACKEND_LABELS[tts.backend];
  const device = tts.device ? ` (${tts.device})` : "";
  const state = tts.available === null ? "checking" : tts.available ? "available" : "unavailable";
  let detail = `${label}${device}, ${state}`;
  if (tts.degraded && tts.detail) detail += `, ${tts.detail}`;
  const job = tts.last_job;
  if (job?.outcome === "success") detail += `; last job succeeded ${formatTimeAgo(job.at, now)}`;
  else if (job) {
    const cls = job.error_class ? ` (${job.error_class})` : "";
    detail += `; last job failed ${formatTimeAgo(job.at, now)}${cls}`;
  }
  return detail;
}
