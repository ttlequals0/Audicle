import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedUrlActions from "./FeedUrlActions";

const mocks = vi.hoisted(() => ({ addPage: false, pending: false }));
vi.mock("../lib/culvert", async () => ({
  ...(await vi.importActual<typeof import("../lib/culvert")>("../lib/culvert")),
  useCulvert: () => (mocks.pending ? { isPending: true } : { data: { status: { addPage: mocks.addPage } } }),
}));
vi.mock("./QrCode", () => ({
  default: ({ value, label }: { value: string; label: string }) => <svg role="img" aria-label={label} data-value={value} />,
}));

const LOCAL = "http://your-server:8000/rss/feed.xml?key=l";
const REMOTE = "https://relay.example.com/r/abc123/feed.xml?key=abc123";

function renderActions(remoteUrl: string = REMOTE) {
  return render(<FeedUrlActions title="Tech Reads" url={LOCAL} remoteUrl={remoteUrl} />);
}
const openRemote = (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole("button", { name: "QR code for remote Tech Reads" }));
const code = () => screen.getByRole("img").getAttribute("data-value");

describe("FeedUrlActions remote QR", () => {
  beforeEach(() => {
    mocks.addPage = false;
    mocks.pending = false;
  });
  afterEach(cleanup);

  it("shows one add-page code with no platform step", async () => {
    mocks.addPage = true;
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    expect(code()).toBe(`https://relay.example.com/add#${REMOTE}`);
    expect(screen.getByRole("img", { name: "QR code to add Tech Reads on your phone" })).toBeInTheDocument();
    expect(screen.getByText("Scan with your phone's camera, then pick your podcast app.")).toBeInTheDocument();
    expect(screen.getByText(/contain the feed key/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "iPhone or iPad" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Switch to/ })).not.toBeInTheDocument();
  });

  it("shows neither a code nor the phone choice while the relay status loads", async () => {
    mocks.pending = true;
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "iPhone or iPad" })).not.toBeInTheDocument();
  });

  it("asks for the phone first and draws no code until a choice", async () => {
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    expect(screen.getByText("Which phone are you adding this feed to?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "iPhone or iPad" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Android" })).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("holds the plain https address for iPhone with the manual-follow text", async () => {
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "iPhone or iPad" }));
    expect(code()).toBe(REMOTE);
    expect(screen.getByRole("img", { name: "QR code to add Tech Reads on iPhone or iPad" })).toBeInTheDocument();
    expect(screen.getByText(/Follow a Show by URL/)).toBeInTheDocument();
    expect(screen.getByText(/contain the feed key/)).toBeInTheDocument();
  });

  it("holds pcast:// for Android and switches back and forth", async () => {
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "Android" }));
    expect(code()).toBe(`pcast://${REMOTE}`);
    expect(screen.getByText("Scan with your phone's camera, then open the link in your podcast app.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Switch to iPhone or iPad" }));
    expect(code()).toBe(REMOTE);
    await user.click(screen.getByRole("button", { name: "Switch to Android" }));
    expect(code()).toBe(`pcast://${REMOTE}`);
  });

  it("never uses the add page for an http address", async () => {
    mocks.addPage = true;
    const user = userEvent.setup();
    renderActions("http://relay.example.com/f?key=k");
    await openRemote(user);
    expect(screen.getByRole("button", { name: "iPhone or iPad" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "iPhone or iPad" }));
    expect(code()).toBe("podcast://relay.example.com/f?key=k");
    expect(screen.queryByText(/Follow a Show by URL/)).not.toBeInTheDocument();
  });

  it("starts at the platform choice after closing and reopening", async () => {
    const user = userEvent.setup();
    renderActions();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "Android" }));
    await openRemote(user);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    await openRemote(user);
    expect(screen.getByRole("button", { name: "iPhone or iPad" })).toBeInTheDocument();
  });

  it("keeps the local code on the local URL", async () => {
    mocks.addPage = true;
    const user = userEvent.setup();
    renderActions();
    await user.click(screen.getByRole("button", { name: "QR code for local Tech Reads" }));
    expect(code()).toBe(LOCAL);
  });

  it.each([false, true])("copies the plain remote URL (add page %s)", async (addPage) => {
    mocks.addPage = addPage;
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    renderActions();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "Copy remote feed URL for Tech Reads" }));
    expect(writeText).toHaveBeenCalledWith(REMOTE);
  });
});
