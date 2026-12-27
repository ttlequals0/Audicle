import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import M4bExport from "./M4bExport";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

vi.mock("../lib/api", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    status: number;
    reason: string | null;
    constructor(status: number, reason: string | null) {
      super(reason ?? `HTTP ${status}`);
      this.status = status;
      this.reason = reason;
    }
  },
}));

const status = (over: Record<string, unknown> = {}) => ({
  state: "none",
  stale: false,
  chapters_included: 0,
  chapters_total: 3,
  skipped: [],
  size_bytes: null,
  duration_secs: null,
  bitrate_kbps: null,
  built_at: null,
  error: null,
  download_available: false,
  ...over,
});

const built = {
  state: "ready",
  size_bytes: 52_428_800 + 1_048_576 * 0.3,
  duration_secs: 9000,
  bitrate_kbps: 64,
  built_at: "2026-01-01T00:00:00Z",
  chapters_included: 2,
  download_available: true,
};

let current = status();
const detailFetches = () =>
  apiMock.mock.calls.filter(([p, o]) => p === "/api/v1/books/b1/m4b" && !o?.method).length;

const row = (over: Record<string, unknown> = {}) => ({
  book_id: "b1",
  title: "Bad Blood",
  m4b_state: "none",
  m4b_stale: false,
  m4b_download_available: false,
  ...over,
});

function renderIt(book = row()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <M4bExport book={book as never} />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  localStorage.clear();
  current = status();
  apiMock.mockImplementation((path: string) => {
    if (path === "/api/v1/settings")
      return Promise.resolve({ values: { QUEUE_POLL_INTERVAL_SECONDS: 0.05 }, defaults: {} });
    return Promise.resolve(current);
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("M4bExport", () => {
  it("offers Build audiobook when nothing is built, with no download and no detail fetch", async () => {
    renderIt();
    expect(await screen.findByRole("button", { name: /Build audiobook/ })).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Rebuild/ })).not.toBeInTheDocument();
    expect(detailFetches()).toBe(0);
  });

  it("build posts through the api client and shows the queued state", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings") return Promise.resolve({ values: {}, defaults: {} });
      if (options?.method === "POST") current = status({ state: "queued" });
      return Promise.resolve(current);
    });
    renderIt();
    await user.click(await screen.findByRole("button", { name: /Build audiobook/ }));
    expect(apiMock).toHaveBeenCalledWith("/api/v1/books/b1/m4b", { method: "POST" });
    expect(await screen.findByText("Waiting to build")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Build audiobook|Rebuild/ })).not.toBeInTheDocument();
  });

  it("shows the server reason when the build cannot start", async () => {
    const user = userEvent.setup();
    const { ApiError } = await import("../lib/api");
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings") return Promise.resolve({ values: {}, defaults: {} });
      return options?.method === "POST" ? Promise.reject(new ApiError(404, "book not found")) : Promise.resolve(current);
    });
    renderIt();
    await user.click(await screen.findByRole("button", { name: /Build audiobook/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("book not found");
  });

  it("ready: download link from the list row, no rebuild, details on demand", async () => {
    const user = userEvent.setup();
    current = status(built);
    renderIt(row({ m4b_state: "ready", m4b_download_available: true }));
    const link = await screen.findByRole("link", { name: /Download audiobook/ });
    expect(link).toHaveAttribute("href", "/api/v1/books/b1/m4b/download");
    expect(link).toHaveAttribute("download");
    expect(screen.queryByRole("button", { name: /Rebuild/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/out of date/)).not.toBeInTheDocument();
    expect(detailFetches()).toBe(0);
    await user.click(screen.getByRole("button", { name: /Audiobook details/ }));
    expect(await screen.findByText(/50\.3 MB, 2h 30m - 2 of 3 chapters/)).toBeInTheDocument();
  });

  it("stale: rebuild button and out-of-date note", async () => {
    renderIt(row({ m4b_state: "ready", m4b_stale: true, m4b_download_available: true }));
    expect(await screen.findByRole("button", { name: /Rebuild/ })).toBeInTheDocument();
    expect(screen.getByText("This file is out of date.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download audiobook/ })).toBeInTheDocument();
  });

  it.each(["queued", "building"])("%s with a stale file offers no build action", async (state) => {
    current = status({ ...built, state, stale: true });
    renderIt(row({ m4b_state: state, m4b_stale: true, m4b_download_available: true }));
    await screen.findByRole("link", { name: /Download audiobook/ });
    expect(screen.queryByRole("button", { name: /Build audiobook|Rebuild/ })).not.toBeInTheDocument();
  });

  it("failed with a previous file: error, rebuild and the download link", async () => {
    current = status({ ...built, state: "failed", error: "encoder exploded" });
    renderIt(row({ m4b_state: "failed", m4b_download_available: true }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Build failed: encoder exploded");
    expect(screen.getByRole("button", { name: /Rebuild/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download audiobook/ })).toBeInTheDocument();
  });

  it("failed without a file: rebuild but no download", async () => {
    current = status({ state: "failed", error: "no chapter of this book has published audio" });
    renderIt(row({ m4b_state: "failed" }));
    expect(await screen.findByRole("button", { name: /Rebuild/ })).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("lists skipped chapters with reasons when the details are open", async () => {
    const user = userEvent.setup();
    current = status({
      ...built,
      skipped: [{ index: 3, title: "Chapter 3", reason: "no published audio" }],
    });
    renderIt(row({ m4b_state: "ready", m4b_download_available: true }));
    await user.click(await screen.findByRole("button", { name: /Audiobook details/ }));
    expect(await screen.findByText("Chapter 3: no published audio")).toBeInTheDocument();
  });

  it.each(["queued", "building"])("polls the detail while %s and stops once ready", async (state) => {
    current = status(state === "building" ? { ...built, state } : { state });
    renderIt(row({ m4b_state: state }));
    await waitFor(() => expect(detailFetches()).toBeGreaterThan(2));
    current = status(built);
    await screen.findByText("Ready");
    const seen = detailFetches();
    await new Promise((r) => setTimeout(r, 300));
    expect(detailFetches()).toBeLessThanOrEqual(seen + 1);
  });

  it.each(["none", "ready"])("makes no detail request while %s and closed", async (state) => {
    renderIt(row({ m4b_state: state }));
    await screen.findByText(/Audiobook:/);
    await new Promise((r) => setTimeout(r, 200));
    expect(detailFetches()).toBe(0);
  });
});
