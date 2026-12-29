import { type ReactNode, type RefObject, type SyntheticEvent, useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";

const FOCUSABLE =
  "summary,a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex='-1'])";

const DIALOG = "[role='dialog'][aria-modal='true']";

function isTopDialog(panel: HTMLElement | null) {
  const dialogs = document.querySelectorAll<HTMLElement>(DIALOG);
  return panel === dialogs[dialogs.length - 1];
}

// Escape closes only the top dialog.
export function useEscape(onClose: () => void, enabled = true, panelRef?: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if (panelRef?.current && !isTopDialog(panelRef.current)) return;
      e.preventDefault();
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, enabled, panelRef]);
}

let dialogTrigger: HTMLElement | null = null;

// WebKit does not focus buttons on pointer activation; call from the opener's onClick.
export function captureDialogTrigger(source: SyntheticEvent | HTMLElement) {
  if (source instanceof HTMLElement) {
    dialogTrigger = source;
    return;
  }
  dialogTrigger =
    source.type === "click" && source.target instanceof Element ? source.target.closest<HTMLElement>(FOCUSABLE) : null;
}

const inertLocks = new Map<HTMLElement, { count: number; previous: boolean }>();
let scrollLocks = 0;
let previousOverflow = "";

// Keeps Tab inside the dialog, makes the page behind it inert, locks body scroll,
// and returns focus to the opener on close.
function useFocusTrap(panelRef: RefObject<HTMLElement | null>) {
  const returnFocus = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    if (!returnFocus.current) {
      returnFocus.current =
        dialogTrigger?.isConnected && !panel.contains(dialogTrigger)
          ? dialogTrigger
          : (document.activeElement as HTMLElement | null);
      dialogTrigger = null;
    }
    const previous = returnFocus.current;
    if (scrollLocks++ === 0) previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const dialogs = document.querySelectorAll(DIALOG);
    const topDialog = dialogs[dialogs.length - 1] ?? null;
    const siblings: HTMLElement[] = [];
    let branch: HTMLElement = panel;
    while (branch.parentElement) {
      for (const sibling of Array.from(branch.parentElement.children)) {
        if (sibling instanceof HTMLElement && sibling !== branch && !sibling.contains(topDialog)) {
          const lock = inertLocks.get(sibling) ?? { count: 0, previous: sibling.inert };
          lock.count++;
          inertLocks.set(sibling, lock);
          siblings.push(sibling);
          sibling.inert = true;
        }
      }
      branch = branch.parentElement;
      if (branch === document.body) break;
    }

    const targets = () =>
      Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (el) => el.tabIndex >= 0 && !el.closest("[inert],[hidden]")
      );
    (targets()[0] ?? panel).focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab" || !isTopDialog(panel)) return;
      const items = targets();
      e.preventDefault();
      if (items.length === 0) return;
      const index = items.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey ? (index <= 0 ? items.length - 1 : index - 1) : (index + 1) % items.length;
      items[next].focus();
    };
    const onFocus = (e: FocusEvent) => {
      if (isTopDialog(panel) && !panel.contains(e.target as Node)) (targets()[0] ?? panel).focus();
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("focusin", onFocus);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("focusin", onFocus);
      for (const sibling of siblings) {
        const lock = inertLocks.get(sibling)!;
        if (--lock.count === 0) {
          sibling.inert = lock.previous;
          inertLocks.delete(sibling);
        }
      }
      if (--scrollLocks === 0) document.body.style.overflow = previousOverflow;
      queueMicrotask(() => {
        if (!panel.isConnected && previous?.isConnected && !previous.closest("[inert]")) previous.focus?.();
      });
    };
  }, [panelRef]);
}

function CloseButton({ onClick, disabled = false }: { onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      className="btn-ghost shrink-0 w-11 px-0"
      aria-label="Close dialog"
      onClick={onClick}
      disabled={disabled}
    >
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
        <path d="M6 6l12 12M18 6L6 18" />
      </svg>
    </button>
  );
}

type ModalProps = ({ ariaLabelledBy: string; ariaLabel?: never } | { ariaLabel: string; ariaLabelledBy?: never }) & {
  onClose: () => void;
  // Escape closes by default; pass false for a dialog that must not.
  closeOnEscape?: boolean;
  closeOnBackdrop?: boolean;
  panelClassName?: string;
  // Fixed above or below the scrolling body; with either set, only children scroll.
  header?: ReactNode;
  // Disables the header close button, for example while a request is pending.
  closeDisabled?: boolean;
  footer?: ReactNode;
  children: ReactNode;
};

export function Modal({
  onClose,
  closeOnEscape = true,
  closeOnBackdrop = false,
  ariaLabelledBy,
  ariaLabel,
  panelClassName = "",
  header,
  closeDisabled = false,
  footer,
  children,
}: ModalProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const pressedBackdrop = useRef(false);
  useEscape(onClose, closeOnEscape, panelRef);
  useFocusTrap(panelRef);
  const split = header !== undefined || footer !== undefined;

  return createPortal(
    <div
      className="modal-backdrop"
      data-testid="modal-backdrop"
      onMouseDown={(e) => {
        pressedBackdrop.current = e.target === e.currentTarget;
      }}
      onClick={
        closeOnBackdrop
          ? (e) => {
              // A drag that began in the panel (text selection) must not close it.
              if (e.target === e.currentTarget && pressedBackdrop.current) onClose();
            }
          : undefined
      }
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={ariaLabelledBy}
        aria-label={ariaLabel}
        tabIndex={-1}
        className={`modal-panel ${panelClassName}`}
      >
        {split ? (
          <>
            {header !== undefined && (
              <div className="modal-header">
                {header}
                <CloseButton onClick={onClose} disabled={closeDisabled} />
              </div>
            )}
            <div className="modal-body">{children}</div>
            {footer !== undefined && <div className="modal-footer">{footer}</div>}
          </>
        ) : (
          children
        )}
      </div>
    </div>,
    document.body
  );
}

interface ConfirmModalProps {
  title: string;
  children?: ReactNode;
  confirmLabel?: string;
  busyLabel?: string;
  destructive?: boolean;
  pending?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function ConfirmModal({
  title,
  children,
  confirmLabel = "Delete",
  busyLabel = "Deleting...",
  destructive = true,
  pending = false,
  onCancel,
  onConfirm,
}: ConfirmModalProps) {
  const titleId = useId();
  return (
    <Modal
      onClose={onCancel}
      closeOnEscape={!pending}
      closeDisabled={pending}
      ariaLabelledBy={titleId}
      panelClassName="max-w-md"
      header={
        <h2 id={titleId} className="min-w-0 break-words text-lg font-bold">
          {title}
        </h2>
      }
      footer={
        <>
          <button type="button" className="btn-ghost" onClick={onCancel} disabled={pending}>
            Cancel
          </button>
          <button
            type="button"
            className={destructive ? "btn-ghost btn-danger" : "btn-primary"}
            onClick={onConfirm}
            disabled={pending}
          >
            {pending ? busyLabel : confirmLabel}
          </button>
        </>
      }
    >
      <div className="space-y-3 p-4 text-sm">{children}</div>
    </Modal>
  );
}
