import { cleanup, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import CulvertSettings from "./CulvertSettings";
import { ApiError } from "../lib/api";
import {
  CULVERT_ACCEPTABLE_USE_URL,
  CULVERT_DOCS_URL,
  CULVERT_PRIVACY_URL,
  STATE_TEXT,
  lastErrorText,
  stateText,
  type Culvert,
  type CulvertState,
} from "../lib/culvert";
import { SECRET_ENCRYPTION_DOCS_URL } from "../lib/docs";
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
  crypto_ready: true,
  feed_auth_enabled: false,
  remote_base: null,
  status: { state, lastError: null, lastConnectedAt: null, addPage: false },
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
    expect(screen.getByText("Turn on Culvert?")).toBeInTheDocument();
    expect(screen.getByText(/feed keys will be turned on/i)).toBeInTheDocument();
    expect(puts()).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Turn on Culvert" }));
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: true } }]));
  });

  it("shows the pre-enable notice with its bullets and both policy links", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    expect(screen.getByText("Your feed address becomes public through the Culvert relay.")).toBeInTheDocument();
    expect(
      screen.getByText(
        /Your feeds and audio pass through the relay to reach your podcast app\. The official relay keeps no copy and no record of what you listen to\./
      )
    ).toBeInTheDocument();
    expect(screen.getByText(/This server must stay on/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "acceptable use policy" })).toHaveAttribute("href", CULVERT_ACCEPTABLE_USE_URL);
    expect(screen.getByRole("link", { name: "privacy statement" })).toHaveAttribute("href", CULVERT_PRIVACY_URL);
  });

  it("shows the Culvert docs link and the intro", async () => {
    renderWithClient(<CulvertSettings />);
    const link = await screen.findByRole("link", { name: "Culvert docs" });
    expect(link).toHaveAttribute("href", CULVERT_DOCS_URL);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noreferrer");
    expect(screen.getByText(/so this server needs no open port/)).toBeInTheDocument();
  });

  it("switches the relay sentence on whether the server is the default", async () => {
    current = culvert({ server_url: "https://other.example.com" });
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    expect(screen.getByText(/run by someone else, and its operator decides what it keeps/)).toBeInTheDocument();
    expect(screen.queryByText(/official relay keeps no copy/)).not.toBeInTheDocument();
  });

  it("shows the feed key bullet only while the default feed has no key requirement", async () => {
    current = culvert({ feed_auth_enabled: true });
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    expect(screen.getByText("Turn on Culvert?")).toBeInTheDocument();
    expect(screen.queryByText(/feed keys will be turned on/i)).not.toBeInTheDocument();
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
      { enabled: true, status: { state: "offline", lastError: "http_502", lastConnectedAt: null, addPage: false } },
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
    expect(screen.getByRole("alert")).toHaveTextContent(/every remote feed URL changes/i);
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
          return Promise.reject(
            new ApiError(409, { error: "Move your address?", status: 409, details: { code: "relay_address_exists" } })
          );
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
    expect(await screen.findByRole("alert")).toHaveTextContent(/every remote feed URL changes/i);
    await user.click(screen.getByRole("button", { name: "Change server" }));
    await waitFor(() =>
      expect(puts().at(-1)).toEqual({ path: "/api/v1/culvert", body: { server_url: "https://other.example.com", confirm: true } })
    );
  });

  it("does not read the message text: a 409 without the code is an ordinary failure", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((_path: string, init?: { method?: string }) =>
      init?.method === "PUT"
        ? Promise.reject(new ApiError(409, { error: "A different relay server needs a new address.", status: 409 }))
        : Promise.resolve(current)
    );
    renderWithClient(<CulvertSettings />);
    fireEvent.change(await screen.findByLabelText("Relay server"), { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    expect(await screen.findByText("A different relay server needs a new address.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change server" })).not.toBeInTheDocument();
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
  it("shows no encryption notice when encryption is ready", async () => {
    renderWithClient(<CulvertSettings />);
    expect(await screen.findByRole("switch", { name: "Use Culvert" })).toBeEnabled();
    expect(screen.queryByText(/needs secret encryption/i)).not.toBeInTheDocument();
  });

  it("explains the missing key, links the docs and blocks turning on", async () => {
    current = culvert({ crypto_ready: false });
    renderWithClient(<CulvertSettings />);
    const toggle = await screen.findByRole("switch", { name: "Use Culvert" });
    expect(toggle).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent(/needs secret encryption.*AUDICLE_MASTER_PASSPHRASE.*restart/i);
    expect(screen.getByRole("link", { name: "How to set it up" })).toHaveAttribute("href", SECRET_ENCRYPTION_DOCS_URL);
    fireEvent.click(toggle);
    expect(screen.queryByRole("button", { name: "Turn on Culvert" })).not.toBeInTheDocument();
    expect(puts()).toHaveLength(0);
  });

  it("disables the Turn on button if the key goes away while the disclosure is open", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    expect(await screen.findByRole("button", { name: "Turn on Culvert" })).toBeEnabled();
  });

  it("still turns Culvert off when the key is lost", async () => {
    current = culvert({ enabled: true, crypto_ready: false }, "address_lost");
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    const toggle = await screen.findByRole("switch", { name: "Use Culvert" });
    expect(screen.getByText(/needs secret encryption/i)).toBeInTheDocument();
    expect(toggle).toBeEnabled();
    await user.click(toggle);
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: false } }]));
  });

  it("shows the server message for an encryption 409 on a server change, not the move warning", async () => {
    const user = userEvent.setup();
    const message = "Secret encryption must be set up before Culvert can store its address.";
    apiMock.mockImplementation((_path: string, init?: { method?: string }) =>
      init?.method === "PUT" ? Promise.reject(new ApiError(409, { error: message })) : Promise.resolve(current)
    );
    renderWithClient(<CulvertSettings />);
    fireEvent.change(await screen.findByLabelText("Relay server"), { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change server" })).not.toBeInTheDocument();
  });
});
