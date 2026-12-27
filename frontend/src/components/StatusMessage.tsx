import { useState } from "react";
import { errorMessage } from "../lib/feeds";

export interface Msg {
  text: string;
  ok: boolean;
}

// A bare string reads as a failure when it says so, as the Settings messages always have.
const FAILURE = /failed|error|cannot|incorrect|unable|invalid|must be/i;

export default function StatusMessage({
  msg,
  as: Tag = "span",
}: {
  msg: Msg | string | null;
  as?: "span" | "p";
}) {
  if (!msg) return null;
  const { text, ok } = typeof msg === "string" ? { text: msg, ok: !FAILURE.test(msg) } : msg;
  return (
    <Tag className={`text-sm ${ok ? "text-accent" : "text-danger"}`} role={ok ? "status" : "alert"}>
      {text}
    </Tag>
  );
}

// The message beside an action: `fail("Save failed")` is a ready `onError` handler.
export function useStatusMessage() {
  const [msg, setMsg] = useState<Msg | null>(null);
  return {
    msg,
    clear: () => setMsg(null),
    succeed: (text: string) => setMsg({ ok: true, text }),
    fail: (fallback: string) => (e: unknown) => setMsg({ ok: false, text: errorMessage(e, fallback) }),
    // Drop a failure that describes input the user has since changed.
    clearFailure: () => setMsg((m) => (m && !m.ok ? null : m)),
  };
}
