import { cleanup, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import CulvertSettings from "./CulvertSettings";
import { ApiError } from "../lib/api";
import { STATE_TEXT, lastErrorText, stateText, type Culvert, type CulvertState } from "../lib/culvert";
import { renderWithClient } from "../test/feedFixtures";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

vi.mock("../lib/api", async () => ({
  ...(await vi.importActual<typeof import("../lib/api")>("../lib/api")),
  api: apiMock,
}));

const DEFAULT_URL = "https://relay.example.com";

const culvert = (over: Partial<Culvert> = {}, state: CulvertState = "disabled"): Culvert => ({
  enabled: false,
  server_url: DEFAULT_URL,
  default_server_url: DEFAULT_URL,
  identity_exists: false,
  feed_auth_enabled: false,
  remote_base: null,
  status: { state, lastError: null, lastConnectedAt: null },
  ...over,
});

let current: Culvert;

const puts = () =>
  apiMock.mock.calls
    .filter(([, init]) => (init as { method?: string } | undefined)?.method === "PUT")
    .map(([path, init]) => ({ path, body: JSON.parse((init as { body: string }).body) }));

beforeEach(() => {
  current = culvert();
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/culvert" && init?.method === "PUT") {
      const body = JSON.parse(init.body!);
      current = {
        ...current,
        enabled: body.enabled ?? current.enabled,
        server_url: body.server_url ?? current.server_url,
      };
      return Promise.resolve(current);
    }
    if (path === "/api/v1/culvert") return Promise.resolve(current);
    return Promise.resolve([]);
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("Culvert status text", () => {
  it("covers every state except disabled", () => {
    const states: CulvertState[] = [
      "connecting", "connected", "reconnecting", "offline", "limited",
      "address_lost", "secret_rejected", "in_use_elsewhere", "version_not_supported", "unknown",
    ];
    for (const s of states) expect(STATE_TEXT[s as keyof typeof STATE_TEXT].message).not.toBe("");
    expect(stateText("disabled")).toBeNull();
    expect(stateText("connected")?.label).toBe("Connected");
  });

  it("falls back to the unknown text for a state it does not know", () => {
    expect(stateText("brand_new" as CulvertState)?.label).toBe("No status yet");
  });

  it("turns error codes into plain phrases", () => {
    expect(lastErrorText("bad_url")).toBe("the relay server URL is not valid");
    expect(lastErrorText("http_503")).toBe("the relay answered with status 503");
    expect(lastErrorText("connect_timeout")).toBe("the connection failed (timeout)");
    expect(lastErrorText("odd_code")).toBe("odd_code");
  });
});

describe("Culvert settings", () => {
  it("shows the disclosure before turning on, then sends enabled: true", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    expect(screen.getByText(/turns feed keys on for every feed/i)).toBeInTheDocument();
    expect(screen.getByText(/relay operator can see/i)).toBeInTheDocument();
    expect(puts()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Turn on Culvert" }));
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: true } }]));
  });

  it("cancels the disclosure without a request", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Turn on Culvert" })).not.toBeInTheDocument();
    expect(puts()).toHaveLength(0);
  });

  it("turns off with one request", async () => {
    current = culvert({ enabled: true }, "connected");
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: false } }]));
  });

  it("shows the status line and the public address when connected", async () => {
    current = culvert({ enabled: true, remote_base: "https://relay.example.com/r/abc" }, "connected");
    renderWithClient(<CulvertSettings />);
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText(/relay is serving your feeds/i)).toBeInTheDocument();
    expect(screen.getByTestId("culvert-address")).toHaveTextContent("https://relay.example.com/r/abc");
  });

  it("shows the last error while not connected", async () => {
    current = culvert(
      { enabled: true, status: { state: "offline", lastError: "http_502", lastConnectedAt: null } },
      "offline"
    );
    renderWithClient(<CulvertSettings />);
    expect(await screen.findByText("Offline")).toBeInTheDocument();
    expect(screen.getByText(/the relay answered with status 502/)).toBeInTheDocument();
  });

  it("sends a server change without an address straight away, no confirm", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    const field = await screen.findByLabelText("Relay server");
    fireEvent.change(field, { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    await waitFor(() =>
      expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { server_url: "https://other.example.com" } }])
    );
  });

  it("warns before moving an existing address and only then sends confirm: true", async () => {
    current = culvert({ identity_exists: true });
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    const field = await screen.findByLabelText("Relay server");
    fireEvent.change(field, { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/every remote URL changes and listeners must subscribe again/i);
    expect(puts()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Change server" }));
    await waitFor(() =>
      expect(puts()).toEqual([
        { path: "/api/v1/culvert", body: { server_url: "https://other.example.com", confirm: true } },
      ])
    );
  });

  it("warns on a server 409 and resends with confirm: true", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((_path: string, init?: { method?: string; body?: string }) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(init.body!);
        if (!body.confirm) {
          return Promise.reject(new ApiError(409, { detail: "A different relay server needs a new address.", status: 409 }));
        }
        current = { ...current, server_url: body.server_url };
        return Promise.resolve(current);
      }
      return Promise.resolve(current);
    });
    renderWithClient(<CulvertSettings />);
    const field = await screen.findByLabelText("Relay server");
    fireEvent.change(field, { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/every remote URL changes and listeners must subscribe again/i);
    await user.click(screen.getByRole("button", { name: "Change server" }));
    await waitFor(() =>
      expect(puts().at(-1)).toEqual({ path: "/api/v1/culvert", body: { server_url: "https://other.example.com", confirm: true } })
    );
  });

  it("still shows a non-confirm failure message", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((_path: string, init?: { method?: string }) =>
      init?.method === "PUT"
        ? Promise.reject(new ApiError(400, { detail: "server_url must be an https URL with a host and no path", status: 400 }))
        : Promise.resolve(current)
    );
    renderWithClient(<CulvertSettings />);
    fireEvent.change(await screen.findByLabelText("Relay server"), { target: { value: "http://x.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    expect(await screen.findByText("server_url must be an https URL with a host and no path")).toBeInTheDocument();
  });
});
