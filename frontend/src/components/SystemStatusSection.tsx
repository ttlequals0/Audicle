import { useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { stateText } from "../lib/culvert";
import { formatTimeAgo, formatUptime } from "../lib/format";
import {
  SYSTEM_STATUS_KEY,
  culvertHealth,
  fetchSystemStatus,
  llmDetail,
  llmHealth,
  rollupHealth,
  ttsDetail,
  ttsHealth,
  useSystemStatus,
  type RowTone,
  type Rollup,
  type SystemStatus,
} from "../lib/systemStatus";
import { DANGER_TONE, WARNING_TONE } from "../lib/tones";
import CollapsibleSection from "./CollapsibleSection";
import ExpandChevron from "./ExpandChevron";
import { SettingsSearchContext } from "./SettingsSearchContext";
import UpdateStatusPanel from "./UpdateStatusPanel";

const PILL: Record<Rollup, string> = {
  checking: "border-line text-dim",
  healthy: "border-accent/50 bg-accent/10 text-accent",
  warning: WARNING_TONE,
  critical: DANGER_TONE,
};
const PILL_LABEL: Record<Rollup, string> = {
  checking: "Checking",
  healthy: "Healthy",
  warning: "Warning",
  critical: "Critical",
};
const DOT: Record<RowTone, string> = {
  healthy: "bg-accent",
  warning: "bg-warning",
  critical: "bg-danger",
  neutral: "bg-mute",
};
const FOCUS = "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-accent focus-visible:outline-offset-2";
// One box for plain rows and disclosure toggles, so every row lines up.
const ROW = "flex items-start gap-2 text-sm py-3 min-h-11";

function Row({ tone, label, detail }: { tone: RowTone; label: string; detail?: string }) {
  return (
    <div className={ROW}>
      <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${DOT[tone]}`} aria-hidden="true" />
      <div className="min-w-0">
        <span className="text-fg">{label}</span>
        {detail && <span className="text-dim"> {detail}</span>}
      </div>
    </div>
  );
}

// A health row that opens a detail box; `actions` sit beside the toggle.
function Disclosure({
  id,
  tone,
  name,
  detail,
  actions,
  children,
}: {
  id: string;
  tone: RowTone;
  name: string;
  detail: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const toggle = (
    <button
      type="button"
      onClick={() => setOpen((v) => !v)}
      aria-expanded={open}
      aria-controls={open ? id : undefined}
      className={`min-w-[7rem] flex-1 text-left ${ROW} ${FOCUS}`}
    >
      <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${DOT[tone]}`} aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="text-fg">{name}</span>{" "}
        <span className="text-dim">{detail}</span>
      </span>
      <ExpandChevron expanded={open} />
    </button>
  );
  return (
    <div>
      {actions ? (
        <div className="flex flex-wrap items-start gap-2">
          {toggle}
          {actions}
        </div>
      ) : (
        toggle
      )}
      {open && (
        <div id={id} className="min-w-0 ml-4 mt-1 mb-2 space-y-2 border-l border-line pl-3">
          {children}
        </div>
      )}
    </div>
  );
}

function CulvertRow({ c }: { c: SystemStatus["culvert"] }) {
  const text = c.enabled && c.status ? stateText(c.status.state) : null;
  if (!text) return null;
  return (
    <>
      <Row tone={culvertHealth(c)} label="Culvert" detail={text.label} />
      <p className="pl-4 text-xs text-mute break-words">{text.message}</p>
    </>
  );
}

function TtsRow({ tts }: { tts: SystemStatus["tts"] }) {
  const qc = useQueryClient();
  const [checking, setChecking] = useState(false);
  const [failed, setFailed] = useState(false);
  const check = async () => {
    setChecking(true);
    setFailed(false);
    try {
      await qc.cancelQueries({ queryKey: SYSTEM_STATUS_KEY });
      qc.setQueryData(SYSTEM_STATUS_KEY, await fetchSystemStatus(true));
    } catch {
      setFailed(true);
    } finally {
      setChecking(false);
    }
  };
  const detailLines = [
    tts.checked_at ? `Checked ${formatTimeAgo(tts.checked_at)}` : "Not checked yet",
    tts.model_loaded === null ? null : `Model ${tts.model_loaded ? "loaded" : "not loaded"}`,
    tts.reference_loaded === null ? null : `Reference voice ${tts.reference_loaded ? "loaded" : "not loaded"}`,
  ].filter((line): line is string => line !== null);
  return (
    <>
      <Disclosure
        id="system-status-tts-details"
        tone={ttsHealth(tts)}
        name="Speech (TTS)"
        detail={ttsDetail(tts)}
        actions={
          <button type="button" className="btn-ghost shrink-0" disabled={checking} onClick={check}>
            {checking ? "Checking..." : "Check now"}
          </button>
        }
      >
        {detailLines.map((line) => (
          <div key={line} className="text-xs text-mute break-words">
            {line}
          </div>
        ))}
        {failed && (
          <div role="alert" className="text-xs text-danger">
            The check could not run. Try again.
          </div>
        )}
      </Disclosure>
      {(tts.available === false || tts.degraded) && tts.detail && <p className="pl-4 text-xs text-mute break-words">{tts.detail}</p>}
    </>
  );
}

function SystemHealthPanel({ status }: { status: SystemStatus }) {
  const [open, setOpen] = useState(false);
  const overall = rollupHealth(status);
  return (
    <div className="rounded-lg border border-line mt-4">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? "system-health-rows" : undefined}
        onClick={() => setOpen((v) => !v)}
        className={`w-full flex items-center justify-between gap-2 min-h-11 px-3 py-2 text-left ${FOCUS}`}
      >
        <span className="flex items-center gap-2">
          <span className="text-sm font-bold text-fg">System health</span>
          <span className={`rounded-full border px-2 py-0.5 text-xs font-bold ${PILL[overall]}`}>
            {PILL_LABEL[overall]}
          </span>
        </span>
        <ExpandChevron expanded={open} />
      </button>
      {open && (
        <div id="system-health-rows" className="px-3 pb-3 pt-1 border-t border-line">
          <Row tone={llmHealth(status.llm)} label="LLM provider" detail={llmDetail(status.llm)} />
          <TtsRow tts={status.tts} />
          <CulvertRow c={status.culvert} />
        </div>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-sm text-dim">{label}</p>
      <p className="font-mono text-fg break-all">{value}</p>
    </div>
  );
}

// Above the search and in every category: the page's own search must not hide it.
export default function SystemStatusSection() {
  const q = useSystemStatus();
  return (
    <SettingsSearchContext.Provider value={null}>
      <CollapsibleSection
        title="System status"
        description="Version, uptime and whether the AI provider, speech engine and Culvert are working."
        defaultOpen
      >
        {q.isPending && (
          <p className="text-sm text-dim" role="status">
            Loading system status...
          </p>
        )}
        {q.isError && (
          <div className="flex flex-wrap items-center gap-3">
            <p role="alert" className="text-sm text-danger">
              Could not load the system status.
            </p>
            <button type="button" className="btn-ghost" onClick={() => void q.refetch()}>
              Retry
            </button>
          </div>
        )}
        {q.data && (
          <>
            <div className="grid grid-cols-2 gap-4">
              <Stat label="Version" value={q.data.version} />
              <Stat label="Uptime" value={formatUptime(q.data.uptime_seconds)} />
            </div>
            <SystemHealthPanel status={q.data} />
            <UpdateStatusPanel />
          </>
        )}
      </CollapsibleSection>
    </SettingsSearchContext.Provider>
  );
}
