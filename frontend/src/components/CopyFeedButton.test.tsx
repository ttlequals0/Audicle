import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import CopyFeedButton from "./CopyFeedButton";

const LOCAL = "http://your-server:8000/rss/feed.xml?key=l";
const REMOTE = "https://relay.example.com/r/abc123/feed.xml?key=abc123";

beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const setup = () => userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

describe("CopyFeedButton", () => {
  it("is one Copy URL button without a remote URL, showing Copied for 2 s", async () => {
    const user = setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    render(<CopyFeedButton title="Tech Reads" url={LOCAL} />);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Copy URL for Tech Reads" });
    expect(button).toHaveTextContent("Copy URL");
    expect(button).not.toHaveAttribute("aria-haspopup");
    await user.click(button);
    expect(writeText).toHaveBeenCalledWith(LOCAL);
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
    act(() => void vi.advanceTimersByTime(2100));
    expect(screen.getByRole("button", { name: "Copy URL for Tech Reads" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("shows Copy failed for 4 s when the clipboard refuses", async () => {
    const user = setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    render(<CopyFeedButton title="Tech Reads" url={LOCAL} />);
    await user.click(screen.getByRole("button", { name: "Copy URL for Tech Reads" }));
    expect(await screen.findByRole("button", { name: "Copy failed" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Copy failed");
    act(() => void vi.advanceTimersByTime(3000));
    expect(screen.getByRole("button", { name: "Copy failed" })).toBeInTheDocument();
    act(() => void vi.advanceTimersByTime(1100));
    expect(screen.getByRole("button", { name: "Copy URL for Tech Reads" })).toBeInTheDocument();
  });

  it("is a menu with local and remote items when the feed has a remote URL", async () => {
    const user = setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    render(<CopyFeedButton title="Tech Reads" url={LOCAL} remoteUrl={REMOTE} />);
    const trigger = screen.getByRole("button", { name: "Copy URL for Tech Reads" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    await user.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const items = screen.getAllByRole("menuitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Copy local feed");
    expect(items[0]).toHaveTextContent("For apps on your network");
    expect(items[1]).toHaveTextContent("Copy remote feed");
    expect(items[1]).toHaveTextContent("Works anywhere through Culvert");

    await user.click(items[1]);
    expect(writeText).toHaveBeenCalledWith(REMOTE);
    expect(await screen.findByRole("button", { name: "Copied" })).toHaveAttribute("aria-haspopup", "menu");
    expect(screen.getByRole("status")).toHaveTextContent("Copied");

    await user.click(screen.getByRole("button", { name: "Copied" }));
    await user.click(screen.getByRole("menuitem", { name: /Copy local feed/ }));
    expect(writeText).toHaveBeenLastCalledWith(LOCAL);
  });

  it("opens the menu from the keyboard", async () => {
    const user = setup();
    render(<CopyFeedButton title="Tech Reads" url={LOCAL} remoteUrl={REMOTE} />);
    screen.getByRole("button", { name: "Copy URL for Tech Reads" }).focus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getAllByRole("menuitem")[0]).toHaveFocus();
  });
});
