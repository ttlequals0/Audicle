import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedQrButton from "./FeedQrButton";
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

const renderQr = (remoteUrl: string | null = REMOTE) =>
  render(<FeedQrButton title="Tech Reads" url={LOCAL} remoteUrl={remoteUrl} />);
const openRemote = (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole("button", { name: "Show QR code for the remote feed" }));
const code = () => screen.getByRole("img").getAttribute("data-value");

beforeEach(() => {
  mocks.addPage = false;
  mocks.pending = false;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("FeedQrButton", () => {
  it("is a 44 px labelled icon button that opens the popup and returns focus on close", async () => {
    const user = userEvent.setup();
    renderQr();
    const button = screen.getByRole("button", { name: "Show QR code for the remote feed" });
    expect(button).toHaveAttribute("title", "Show QR code for the remote feed");
    expect(button).toHaveAttribute("aria-expanded", "false");
    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const dialog = screen.getByRole("dialog", { name: "Add to your phone" });
    expect(dialog).toHaveTextContent("Tech Reads");
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await vi.waitFor(() => expect(button).toHaveFocus());
  });

  it("shows one add-page code with no platform step", async () => {
    mocks.addPage = true;
    const user = userEvent.setup();
    renderQr();
    await openRemote(user);
    expect(code()).toBe(`https://relay.example.com/add#${REMOTE}`);
    expect(screen.getByRole("img", { name: "QR code to add Tech Reads on your phone" })).toBeInTheDocument();
    expect(screen.getByText("Scan with your phone's camera, then pick your podcast app.")).toBeInTheDocument();
    expect(screen.getByText(/contain the feed key/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "iPhone or iPad" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Switch to/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy link" })).toBeInTheDocument();
  });

  it("shows neither a code nor the phone choice while the relay status loads", async () => {
    mocks.pending = true;
    const user = userEvent.setup();
    renderQr();
    await openRemote(user);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "iPhone or iPad" })).not.toBeInTheDocument();
  });

  it("asks for the phone first and draws no code until a choice", async () => {
    const user = userEvent.setup();
    renderQr();
    await openRemote(user);
    expect(screen.getByText("Which phone are you adding this feed to?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "iPhone or iPad" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Android" })).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy link" })).not.toBeInTheDocument();
  });

  it("holds the plain https address for iPhone with the manual-follow text", async () => {
    const user = userEvent.setup();
    renderQr();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "iPhone or iPad" }));
    expect(code()).toBe(REMOTE);
    expect(screen.getByRole("img", { name: "QR code to add Tech Reads on iPhone or iPad" })).toBeInTheDocument();
    expect(screen.getByText(/tap Copy link\. In Apple Podcasts.*Follow a Show by URL/)).toBeInTheDocument();
  });

  it("holds pcast:// for Android and switches back and forth", async () => {
    const user = userEvent.setup();
    renderQr();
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
    renderQr("http://relay.example.com/f?key=k");
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "iPhone or iPad" }));
    expect(code()).toBe("podcast://relay.example.com/f?key=k");
    expect(screen.queryByText(/Follow a Show by URL/)).not.toBeInTheDocument();
  });

  it("starts at the platform choice after closing and reopening", async () => {
    const user = userEvent.setup();
    renderQr();
    await openRemote(user);
    await user.click(screen.getByRole("button", { name: "Android" }));
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await openRemote(user);
    expect(screen.getByRole("button", { name: "iPhone or iPad" })).toBeInTheDocument();
  });

  it.each([false, true])("copies the plain remote URL from the footer (add page %s)", async (addPage) => {
    mocks.addPage = addPage;
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    renderQr();
    await openRemote(user);
    if (!addPage) await user.click(screen.getByRole("button", { name: "Android" }));
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(REMOTE);
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("without a remote URL shows the plain local code and a Copy link button", async () => {
    mocks.addPage = true;
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText");
    renderQr(null);
    await user.click(screen.getByRole("button", { name: "Show QR code for the feed" }));
    expect(screen.getByRole("dialog", { name: "Add to your phone" })).toBeInTheDocument();
    expect(code()).toBe(LOCAL);
    expect(screen.getByText("Scan with your phone's camera, then open the link in your podcast app.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "iPhone or iPad" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(LOCAL);
  });

  it("warns about the feed key in the local popup only when the URL has one", async () => {
    const user = userEvent.setup();
    renderQr(null);
    await user.click(screen.getByRole("button", { name: "Show QR code for the feed" }));
    expect(
      screen.getByText("The code and link contain the feed key. Share them only with people who may listen.")
    ).toBeInTheDocument();
    cleanup();
    render(<FeedQrButton title="Tech Reads" url="http://your-server:8000/rss/feed.xml" remoteUrl={null} />);
    await user.click(screen.getByRole("button", { name: "Show QR code for the feed" }));
    expect(screen.queryByText(/contain the feed key/)).not.toBeInTheDocument();
  });
});

describe("FeedUrlActions", () => {
  it("renders the copy control and QR button inline with no Local or Remote labels", () => {
    render(<FeedUrlActions title="Tech Reads" url={LOCAL} remoteUrl={REMOTE} />);
    expect(screen.getByRole("button", { name: "Copy URL for Tech Reads" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show QR code for the remote feed" })).toBeInTheDocument();
    expect(screen.queryByText("Local")).not.toBeInTheDocument();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });
});
