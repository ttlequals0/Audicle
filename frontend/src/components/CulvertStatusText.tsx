import { Culvert, Tone, stateText } from "../lib/culvert";

const TONE_CLASS: Record<Tone, string> = {
  ok: "text-accent",
  warn: "text-warning",
  bad: "text-danger",
  neutral: "text-mute",
};

export default function CulvertStatusText({ data }: { data: Culvert }) {
  const text = data.enabled ? stateText(data.status.state) : null;
  if (!text) return null;
  return (
    <>
      <p className={`text-sm font-bold ${TONE_CLASS[text.tone]}`}>{text.label}</p>
      <p className="text-sm text-mute">{text.message}</p>
    </>
  );
}
