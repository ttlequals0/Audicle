import { useCallback, useEffect, useRef, useState } from "react";

// Copy text to the clipboard; `copied` shows for 2 s, `failed` until the next try or after `failedMs`.
export function useCopy(failedMs?: number) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const failTimer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      clearTimeout(failTimer.current);
    },
    []
  );
  const copy = useCallback(
    async (text: string) => {
      clearTimeout(failTimer.current);
      try {
        await navigator.clipboard.writeText(text);
        setFailed(false);
        setCopied(true);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 2000);
      } catch {
        setCopied(false);
        setFailed(true);
        if (failedMs) failTimer.current = setTimeout(() => setFailed(false), failedMs);
      }
    },
    [failedMs]
  );
  return { copied, failed, copy };
}
