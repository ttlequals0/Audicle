import VoicesWidget from "../VoicesWidget";

export default function VoiceStep() {
  return (
    <div className="space-y-3">
      <p className="text-sm text-mute">
        Upload a short clip of the voice to clone into slot 1. Skip this if your speech backend needs no reference voice.
      </p>
      <VoicesWidget />
    </div>
  );
}
