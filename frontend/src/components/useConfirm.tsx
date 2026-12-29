import { type ReactNode, type SyntheticEvent, useRef, useState } from "react";
import { ConfirmModal, captureDialogTrigger } from "./Modal";

export interface ConfirmRequest {
  title: string;
  body?: ReactNode;
  destructive?: boolean;
  confirmLabel: string;
  busyLabel?: string;
  // Return the mutation promise (mutateAsync) so the dialog stays pending until it settles.
  onConfirm: () => unknown;
}

// Replaces window.confirm: call ask() from the opener's onClick and render `dialog`.
export function useConfirm() {
  const [request, setRequest] = useState<ConfirmRequest | null>(null);
  const [pending, setPending] = useState(false);
  // A ref, because two activations in one tick both see the stale pending state.
  const running = useRef(false);

  const ask = (next: ConfirmRequest, opener?: SyntheticEvent | HTMLElement | null) => {
    if (opener) captureDialogTrigger(opener);
    setRequest(next);
  };

  const confirm = async () => {
    if (!request || running.current) return;
    running.current = true;
    setPending(true);
    try {
      await request.onConfirm();
    } catch {
      // The caller's mutation reports its own error on the page.
    } finally {
      running.current = false;
      setPending(false);
      setRequest(null);
    }
  };

  const dialog = request ? (
    <ConfirmModal
      title={request.title}
      confirmLabel={request.confirmLabel}
      busyLabel={request.busyLabel ?? `${request.confirmLabel}...`}
      destructive={request.destructive ?? true}
      pending={pending}
      onCancel={() => setRequest(null)}
      onConfirm={confirm}
    >
      {request.body}
    </ConfirmModal>
  ) : null;

  return { ask, dialog };
}
