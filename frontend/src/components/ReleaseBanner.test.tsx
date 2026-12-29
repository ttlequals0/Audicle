import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import ReleaseBanner, { DISMISSED_KEY } from "./ReleaseBanner";
import type { UpdateStatus } from "../lib/updates";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("../lib/api", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
}));

const REPO = "https://github.com/ttlequals0/Audicle";

function release(version: string) {
  return { version, release_date: "2026-06-01", url: `${REPO}/releases/tag/v${version}`, notes: "" };
}

function status(patch: Partial<UpdateStatus> = {}): UpdateStatus {
  return {
    current: { version: "1.0.0" },
    stable: release("1.1.0"),
    edge: release("1.2.0-rc1"),
    channel: "stable",
    update_available: true,
    enabled: true,
    ...patch,
  };
}

let current: UpdateStatus;

function renderBanner() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ReleaseBanner pageWidth="max-w-2xl" />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  localStorage.clear();
  current = status();
  apiMock.mockImplementation(() => Promise.resolve(current));
});
afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("ReleaseBanner", () => {
  it("announces the new version with a release notes link", async () => {
    renderBanner();
    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent("Audicle 1.1.0 is available (release notes).");
    const link = screen.getByRole("link", { name: "release notes" });
    expect(link).toHaveAttribute("href", `${REPO}/releases/tag/v1.1.0`);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("link", { name: "Download update" })).not.toBeInTheDocument();
    expect(screen.queryByText(/drag the new app/)).not.toBeInTheDocument();
  });

  it("drops the parentheses when the release has no URL", async () => {
    current = status({ stable: { ...release("1.1.0"), url: null } });
    renderBanner();
    expect(await screen.findByRole("status")).toHaveTextContent(/^Audicle 1\.1\.0 is available\.\s*Dismiss$/);
  });

  it("shows the Mac download and the install line only with a download URL", async () => {
    current = status({ mac_download_url: `${REPO}/releases/download/v1.1.0/Audicle-1.1.0-arm64.dmg` });
    renderBanner();
    const link = await screen.findByRole("link", { name: "Download update" });
    expect(link).toHaveAttribute("href", expect.stringContaining("Audicle-1.1.0-arm64.dmg"));
    expect(screen.getByText("Quit Audicle, then drag the new app into Applications.")).toBeInTheDocument();
  });

  it("follows the selected channel", async () => {
    current = status({ channel: "edge", edge: release("1.2.0") });
    renderBanner();
    expect(await screen.findByRole("status")).toHaveTextContent("Audicle 1.2.0 is available");
  });

  it("remembers a dismissal for that version only", async () => {
    const user = userEvent.setup();
    const first = renderBanner();
    await user.click(await screen.findByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(localStorage.getItem(DISMISSED_KEY)).toBe("1.1.0");
    first.unmount();

    renderBanner();
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/system/updates"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    cleanup();

    current = status({ stable: release("1.2.0") });
    renderBanner();
    expect(await screen.findByRole("status")).toHaveTextContent("Audicle 1.2.0 is available");
  });

  it("stays hidden when checks are off, even if the cache holds a newer release", async () => {
    current = status({ enabled: false });
    renderBanner();
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/system/updates"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("makes one request, to the status route only", async () => {
    renderBanner();
    await screen.findByRole("status");
    expect(apiMock.mock.calls.map(([path]) => path)).toEqual(["/api/v1/system/updates"]);
  });

  it("stays hidden when no update is available", async () => {
    current = status({ update_available: false });
    renderBanner();
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/system/updates"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
