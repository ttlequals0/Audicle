import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import ActionMenu from "./ActionMenu";
import { useConfirm } from "./useConfirm";

function Harness({ onConfirm }: { onConfirm: () => Promise<void> }) {
  const { ask, dialog } = useConfirm();
  return (
    <>
      <button
        type="button"
        onClick={(e) => ask({ title: "Remove it?", confirmLabel: "Remove", busyLabel: "Removing...", onConfirm }, e)}
      >
        Open
      </button>
      {dialog}
    </>
  );
}

afterEach(cleanup);

describe("useConfirm", () => {
  it("cancels without running the action and returns focus to the opener", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<Harness onConfirm={onConfirm} />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByRole("dialog", { name: "Remove it?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Open" })).toHaveFocus());
  });

  it("disables the confirm button while pending and closes when the action settles", async () => {
    const user = userEvent.setup();
    let finish: () => void = () => {};
    const onConfirm = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    render(<Harness onConfirm={onConfirm} />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    await user.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.getByRole("button", { name: "Removing..." })).toBeDisabled();
    await act(async () => finish());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("runs the action once when confirm is activated twice synchronously", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn(() => new Promise<void>(() => {}));
    render(<Harness onConfirm={onConfirm} />);
    await user.click(screen.getByRole("button", { name: "Open" }));
    const button = screen.getByRole("button", { name: "Remove" });
    act(() => {
      button.click();
      button.click();
    });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("returns focus to the menu trigger when a menu item opens the dialog", async () => {
    const user = userEvent.setup();
    function MenuHarness() {
      const { ask, dialog } = useConfirm();
      return (
        <>
          <ActionMenu
            actions={[
              {
                label: "Reprocess",
                hint: "run again",
                run: (trigger) =>
                  ask({ title: "Reprocess it?", confirmLabel: "Reprocess", onConfirm: vi.fn() }, trigger),
              },
            ]}
          />
          {dialog}
        </>
      );
    }
    render(<MenuHarness />);
    await user.click(screen.getByRole("button", { name: "Redo" }));
    await user.click(screen.getByRole("menuitem", { name: /Reprocess/ }));
    expect(screen.getByRole("dialog", { name: "Reprocess it?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Redo" })).toHaveFocus());
  });
});
