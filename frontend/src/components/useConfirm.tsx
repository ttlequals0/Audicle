import { type ReactNode, type SyntheticEvent, useState } from "react";
import { ConfirmModal, captureDialogTrigger } from "./Modal";

export interface ConfirmRequest {
  title: string;
  body?: ReactNode;
  confirmLabel: string;
  busyLabel?: string;
  // Return the mutation promise (mutateAsync) so the dialog stays pending until it settles.
  onConfirm: () => unknown;
}

// Replaces window.confirm: call ask() from the opener's onClick and render `dialog`.
export function useConfirm() {
  const [request, setRequest] = useState<ConfirmRequest | null>(null);
  const [pending, setPending] = useState(false);

  const ask = (next: ConfirmRequest, event?: SyntheticEvent) => {
    if (event) captureDialogTrigger(event);
    setRequest(next);
  };

  const confirm = async () => {
    if (!request) return;
    setPending(true);
    try {
      await request.onConfirm();
    } catch {
      // The caller's mutation reports its own error on the page.
    } finally {
      setPending(false);
      setRequest(null);
    }
  };

  const dialog = request ? (
    <ConfirmModal
      title={request.title}
      confirmLabel={request.confirmLabel}
      busyLabel={request.busyLabel ?? `${request.confirmLabel}...`}
      pending={pending}
      onCancel={() => setRequest(null)}
      onConfirm={confirm}
    >
      {request.body}
    </ConfirmModal>
  ) : null;

  return { ask, dialog };
}
