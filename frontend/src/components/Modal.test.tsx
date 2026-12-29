import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { ConfirmModal, Modal } from "./Modal";

afterEach(cleanup);

function Harness({ onClose = vi.fn(), closeOnBackdrop = false }: { onClose?: () => void; closeOnBackdrop?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <main data-testid="page">
        <button onClick={() => setOpen(true)}>Open</button>
        <button>Other</button>
      </main>
      {open && (
        <Modal
          ariaLabelledBy="t"
          closeOnBackdrop={closeOnBackdrop}
          onClose={() => {
            onClose();
            setOpen(false);
          }}
          header={<h2 id="t">Title</h2>}
          footer={<button>Footer action</button>}
        >
          <input aria-label="Field" />
        </Modal>
      )}
    </>
  );
}

describe("Modal", () => {
  it("opens as a labelled modal dialog with a close button, focused on the first control", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    const dialog = screen.getByRole("dialog", { name: "Title" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(screen.getByRole("button", { name: "Close dialog" })).toHaveFocus();
    expect(document.body.style.overflow).toBe("hidden");
  });

  it("closes on Escape and on the close button", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("closes on a backdrop click only when asked, never on a panel click", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.click(screen.getByTestId("modal-backdrop"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    unmount();

    render(<Harness closeOnBackdrop />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.click(screen.getByRole("dialog"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByTestId("modal-backdrop"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("does not close when a press began in the panel and was released on the backdrop", () => {
    render(<Harness closeOnBackdrop />);
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    const backdrop = screen.getByTestId("modal-backdrop");
    fireEvent.mouseDown(screen.getByRole("dialog"));
    fireEvent.click(backdrop);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.mouseDown(backdrop);
    fireEvent.click(backdrop);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("loops Tab and Shift+Tab inside the dialog", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    const close = screen.getByRole("button", { name: "Close dialog" });
    const footer = screen.getByRole("button", { name: "Footer action" });
    await user.tab();
    expect(screen.getByRole("textbox", { name: "Field" })).toHaveFocus();
    await user.tab();
    expect(footer).toHaveFocus();
    await user.tab();
    expect(close).toHaveFocus();
    await user.tab({ shift: true });
    expect(footer).toHaveFocus();
  });

  it("makes the page inert while open and restores it and focus on close", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open" });
    await user.click(opener);
    // The portal is a body child, so the app container is the inert sibling.
    const page = screen.getByTestId("page").parentElement!;
    expect(page.inert).toBe(true);
    await user.keyboard("{Escape}");
    expect(page.inert).toBeFalsy();
    expect(document.body.style.overflow).toBe("");
    await vi.waitFor(() => expect(opener).toHaveFocus());
  });

  it("lets Escape close only the top dialog", async () => {
    const user = userEvent.setup();
    const outer = vi.fn();
    const inner = vi.fn();
    render(
      <>
        <Modal ariaLabel="Outer" onClose={outer}>
          <button>Outer body</button>
        </Modal>
        <Modal ariaLabel="Inner" onClose={inner}>
          <button>Inner body</button>
        </Modal>
      </>
    );
    await user.keyboard("{Escape}");
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
  });
});

describe("ConfirmModal", () => {
  it("confirms and cancels, and shows the busy label while pending", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const { rerender } = render(
      <ConfirmModal title="Delete feed" onCancel={onCancel} onConfirm={onConfirm}>
        This cannot be undone.
      </ConfirmModal>
    );
    expect(screen.getByRole("dialog", { name: "Delete feed" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);

    rerender(
      <ConfirmModal title="Delete feed" pending onCancel={onCancel} onConfirm={onConfirm}>
        This cannot be undone.
      </ConfirmModal>
    );
    expect(screen.getByRole("button", { name: "Deleting..." })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
