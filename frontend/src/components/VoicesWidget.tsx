import { useState, useEffect, type ReactNode, type SyntheticEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, readCsrf } from "../lib/api";
import { SETUP_STATE_KEY } from "../lib/setup";
import { useVoiceSlots } from "../lib/voices";
import StatusMessage from "./StatusMessage";
import { useConfirm } from "./useConfirm";

const VOICE_ACCEPT = ".wav,.mp3,.m4a,.aac,.flac,.ogg,.oga,.opus,audio/*";

function VoiceUploadButton({
  replace,
  onPick,
}: {
  replace: boolean;
  onPick: (file: File) => void;
}) {
  return (
    <label className="btn-ghost cursor-pointer">
      {replace ? "Replace" : "Upload"}
      <input
        type="file"
        accept={VOICE_ACCEPT}
        className="sr-only"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onPick(f);
          e.target.value = "";
        }}
      />
    </label>
  );
}

// One card per voice slot: badge, name (a rename input), duration, an inline player
// for the stored clip, then Replace / Audition / Clear. Clear is omitted (onClear
// undefined) for the last filled slot, so at least one voice always stays loaded.
function VoiceRow({
  badge,
  name,
  filled,
  durationSecs,
  previewUrl,
  onUpload,
  onAudition,
  auditioning,
  onClear,
}: {
  badge: string;
  name: ReactNode;
  filled: boolean;
  durationSecs: number | null;
  previewUrl: string;
  onUpload: (file: File) => void;
  onAudition: () => void;
  auditioning: boolean;
  onClear?: (e: SyntheticEvent) => void;
}) {
  return (
    <div className="card p-3 space-y-2">
      <div className="flex items-center gap-2">
        <span className="format-badge">{badge}</span>
        {name}
        <span className="text-sm text-mute shrink-0">
          {filled ? `${durationSecs ?? "?"}s` : "empty"}
        </span>
      </div>
      {filled && (
        <audio controls src={previewUrl} className="w-full" aria-label={`Preview reference voice slot ${badge}`} />
      )}
      <div className="flex flex-wrap gap-2">
        <VoiceUploadButton replace={filled} onPick={onUpload} />
        {filled && (
          <button className="btn-ghost" disabled={auditioning} onClick={onAudition}>
            {auditioning ? "Auditioning..." : "Audition"}
          </button>
        )}
        {filled && onClear && (
          <button className="btn-ghost btn-danger" onClick={onClear}>
            Clear
          </button>
        )}
      </div>
    </div>
  );
}

// Voices section: five slots, each with the same controls -- inline preview of the
// stored clip, audition (a TTS sample), replace, and clear. Uploads accept any common
// audio format; the backend transcodes non-WAV to WAV with ffmpeg.
export default function VoicesWidget({ intro }: { intro?: string } = {}) {
  const qc = useQueryClient();
  const slotsQ = useVoiceSlots();
  const [msg, setMsg] = useState<string | null>(null);
  const { ask, dialog } = useConfirm();
  const [auditionUrl, setAuditionUrl] = useState<string | null>(null);
  const [auditioning, setAuditioning] = useState<string | null>(null);
  const [sample, setSample] = useState(
    "But I must explain to you how all this mistaken idea of denouncing of a pleasure and praising pain was born and I will give you a complete account of the system, and expound the actual teachings of the great explorer of the truth, the master-builder of human happiness.",
  );
  // Bumped after any upload/clear so the inline preview <audio> refetches the
  // changed clip instead of replaying the browser-cached one.
  const [bust, setBust] = useState(0);

  useEffect(
    () => () => {
      if (auditionUrl) URL.revokeObjectURL(auditionUrl);
    },
    [auditionUrl]
  );

  const sendForm = async (path: string, method: string, fd?: FormData): Promise<Response> => {
    const headers: Record<string, string> = {};
    const csrf = readCsrf();
    if (csrf) headers["X-CSRF-Token"] = csrf;
    return fetch(path, { method, body: fd, credentials: "include", headers });
  };

  // The setup wizard reads the voice step's state from the server too.
  const refreshSlots = () => {
    qc.invalidateQueries({ queryKey: ["voice-slots"] });
    qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
  };
  const invalidate = () => {
    setBust((b) => b + 1);
    refreshSlots();
  };

  const upload = async (path: string, f: File, ok: string) => {
    setMsg("Uploading...");
    const fd = new FormData();
    fd.append("voice", f);
    const r = await sendForm(path, "POST", fd);
    setMsg(r.ok ? ok : `upload failed (${r.status})`);
    if (r.ok) invalidate();
  };

  const audition = async (key: string, path: string) => {
    if (sample.trim().length < 4) {
      setMsg("Audition sample text must be at least 4 characters");
      return;
    }
    setAuditioning(key);
    setMsg(null);
    const fd = new FormData();
    fd.append("sample_text", sample);
    const r = await sendForm(path, "POST", fd);
    setAuditioning(null);
    if (!r.ok) {
      setMsg(`audition failed (${r.status})`);
      return;
    }
    setAuditionUrl(URL.createObjectURL(await r.blob()));
  };

  const clearSlot = async (slot: number) => {
    try {
      await api(`/api/v1/reference/slots/${slot}`, { method: "DELETE" });
      invalidate();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      setMsg(
        status === 409
          ? "cannot clear the only loaded voice; add another slot first"
          : `slot ${slot} clear failed`,
      );
    }
  };

  const renameSlot = async (slot: number, label: string) => {
    const fd = new FormData();
    fd.append("label", label);
    const r = await sendForm(`/api/v1/reference/slots/${slot}/label`, "PUT", fd);
    setMsg(r.ok ? `slot ${slot} renamed` : `rename failed (${r.status})`);
    if (r.ok) refreshSlots();
  };

  const slots = slotsQ.data ?? [];
  const filledCount = slots.filter((s) => s.filled).length;

  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">
        {intro ??
          "A random filled slot narrates each episode unless you choose a voice on Home. Keep at least one slot loaded. Upload WAV, MP3, M4A, FLAC, or OGG."}
      </p>
      {filledCount > 0 && (
        <div>
          <label className="label" htmlFor="voice-sample">
            Audition sample text
          </label>
          <textarea
            id="voice-sample"
            className="field min-h-[120px] resize-y"
            value={sample}
            onChange={(e) => setSample(e.target.value)}
          />
        </div>
      )}
      <StatusMessage msg={msg} as="p" />
      {auditionUrl && (
        <audio src={auditionUrl} controls autoPlay className="w-full" aria-label="Generated voice audition" />
      )}

      {slots.map((s) => (
        <VoiceRow
          key={s.slot}
          badge={String(s.slot)}
          name={
            <input
              className="field flex-1"
              defaultValue={s.label ?? ""}
              placeholder={`Slot ${s.slot} label`}
              aria-label={`Name for reference voice slot ${s.slot}`}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
              }}
              onBlur={(e) => {
                if ((e.target.value ?? "") !== (s.label ?? "")) renameSlot(s.slot, e.target.value);
              }}
            />
          }
          filled={s.filled}
          durationSecs={s.duration_secs}
          previewUrl={`/api/v1/reference/slots/${s.slot}/preview?v=${bust}`}
          onUpload={(f) => upload(`/api/v1/reference/slots/${s.slot}`, f, `slot ${s.slot} saved`)}
          onAudition={() =>
            audition(`slot-${s.slot}`, `/api/v1/reference/slots/${s.slot}/audition`)
          }
          auditioning={auditioning === `slot-${s.slot}`}
          // The last filled slot has no Clear -- at least one voice must stay loaded.
          onClear={
            s.filled && filledCount > 1
              ? (e) =>
                  ask(
                    {
                      title: `Clear voice slot ${s.slot}?`,
                      confirmLabel: "Clear",
                      busyLabel: "Clearing...",
                      onConfirm: () => clearSlot(s.slot),
                    },
                    e
                  )
              : undefined
          }
        />
      ))}
      {dialog}
    </div>
  );
}
