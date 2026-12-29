import VoicesWidget from "../VoicesWidget";
import { useVoiceSlots } from "../../lib/voices";

export default function VoiceStep({ done }: { done: boolean }) {
  const slots = useVoiceSlots().data ?? [];
  const filled = slots.filter((s) => s.filled);
  const needsName = !done && filled.length > 0 && !filled.some((s) => s.label?.trim());
  return (
    <div className="space-y-3">
      <VoicesWidget intro="Upload a short clip of the voice to clone into slot 1, and give it a name. Accepted formats: WAV, MP3, M4A, FLAC, or OGG. To hear a sample of the cloned voice, enter a sentence under Audition sample text and select Audition; this is optional. Skip this step if your speech backend needs no reference voice." />
      {needsName && <p className="text-sm text-mute">Give the voice a name to continue.</p>}
    </div>
  );
}
