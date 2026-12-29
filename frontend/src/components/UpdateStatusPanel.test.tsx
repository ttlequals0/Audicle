import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import UpdateStatusPanel from "./UpdateStatusPanel";
import type { UpdateCheckSettings, UpdateStatus } from "../lib/updates";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("../lib/api", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    reason: string | null;
    constructor(public status: number, detail: string) {
      super(detail);
      this.reason = detail;
    }
  },
}));

const SETTINGS = "/api/v1/settings/update-check";
const STATUS = "/api/v1/system/updates";

function release(version: string) {
  return { version, release_date: "2026-06-01", url: null, notes: "" };
}

function status(patch: Partial<UpdateStatus> = {}): UpdateStatus {
  return {
    current: { version: "1.0.0", release_date: "2026-05-01" },
    stable: release("1.0.0"),
    edge: release("1.0.0"),
    channel: "stable",
    update_available: false,
    enabled: true,
    ...patch,
  };
}

let settings: UpdateCheckSettings;
let current: UpdateStatus;

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <UpdateStatusPanel />
    </QueryClientProvider>
  );
}

async function openSettings() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /Update settings/ }));
  return user;
}

beforeEach(() => {
  settings = { enabled: true, channel: "stable" };
  current = status();
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === SETTINGS && init?.method === "PUT") {
      settings = { ...settings, ...JSON.parse(init.body ?? "{}") };
      return Promise.resolve(settings);
    }
    return Promise.resolve(path === SETTINGS ? settings : current);
  });
});
afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("UpdateStatusPanel", () => {
  it("renders nothing until both queries have loaded", () => {
    apiMock.mockReturnValue(new Promise(() => undefined));
    renderPanel();
    expect(screen.queryByText(/Running/)).not.toBeInTheDocument();
  });

  it("says it is up to date", async () => {
    renderPanel();
    expect(await screen.findByText(/Running 1\.0\.0 \(stable\)/)).toHaveTextContent("released 2026-05-01");
    expect(screen.getByText("Up to date on the selected channel.")).toBeInTheDocument();
  });

  it("names the available version and channel", async () => {
    current = status({ update_available: true, stable: release("1.1.0") });
    renderPanel();
    expect(await screen.findByText("1.1.0 is available on the stable channel.")).toBeInTheDocument();
  });

  it("says checks are off", async () => {
    settings = { enabled: false, channel: "stable" };
    renderPanel();
    expect(await screen.findByText("Update checks are off.")).toBeInTheDocument();
  });

  it("saves the channel and the switch", async () => {
    renderPanel();
    const user = await openSettings();
    await user.selectOptions(screen.getByLabelText("Channel"), "edge");
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(SETTINGS, { method: "PUT", body: JSON.stringify({ channel: "edge" }) })
    );
    await user.click(screen.getByRole("switch", { name: "Check for updates daily" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(SETTINGS, { method: "PUT", body: JSON.stringify({ enabled: false }) })
    );
    await waitFor(() => expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "false"));
    expect(screen.getByRole("link", { name: "Changelog" })).toHaveAttribute(
      "href",
      "https://github.com/ttlequals0/Audicle/releases"
    );
  });

  it("forces a refresh and shows the result", async () => {
    renderPanel();
    const user = await openSettings();
    current = status({ update_available: true, stable: release("1.1.0") });
    await user.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText("1.1.0 is available on the stable channel.")).toBeInTheDocument();
    expect(apiMock).toHaveBeenCalledWith(`${STATUS}?refresh=true`);
  });

  it("shows the server's reason when a check fails", async () => {
    renderPanel();
    const user = await openSettings();
    apiMock.mockImplementation((path: string) =>
      path === `${STATUS}?refresh=true`
        ? Promise.reject(new (class extends Error {})("boom"))
        : Promise.resolve(path === SETTINGS ? settings : current)
    );
    await user.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not check for updates.");
  });

  it("shows the server's reason when saving fails", async () => {
    const { ApiError } = await import("../lib/api");
    renderPanel();
    const user = await openSettings();
    apiMock.mockImplementation((path: string, init?: { method?: string }) =>
      init?.method === "PUT"
        ? Promise.reject(new ApiError(400, "channel must be stable or edge"))
        : Promise.resolve(path === SETTINGS ? settings : current)
    );
    await user.selectOptions(screen.getByLabelText("Channel"), "edge");
    expect(await screen.findByRole("alert")).toHaveTextContent("channel must be stable or edge");
  });

  it("falls back to its own line when a save fails without a reason", async () => {
    renderPanel();
    const user = await openSettings();
    apiMock.mockImplementation((path: string, init?: { method?: string }) =>
      init?.method === "PUT"
        ? Promise.reject(new Error("network"))
        : Promise.resolve(path === SETTINGS ? settings : current)
    );
    await user.click(screen.getByRole("switch"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not save update settings.");
  });
});
