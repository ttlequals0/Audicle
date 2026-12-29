import { cleanup, screen, waitFor, fireEvent, within } from "@testing-library/react";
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
  status: {
    state,
    lastError: null,
    lastConnectedAt: null,
    idleExpiryDays: 30,
    rotationPending: false,
    expiresAt: null,
    rotation: null,
    addPage: false,
  },
  ...over,
});

const withStatus = (over: Partial<Culvert["status"]>, state: CulvertState, extra: Partial<Culvert> = {}) =>
  culvert({ enabled: true, ...extra, status: { ...culvert({}, state).status, ...over } }, state);

let current: Culvert;
let turnedOn = false;

const posts = () =>
  apiMock.mock.calls
    .filter(([, init]) => (init as { method?: string } | undefined)?.method === "POST")
    .map(([path]) => path);

const puts = () =>
  apiMock.mock.calls
    .filter(([, init]) => (init as { method?: string } | undefined)?.method === "PUT")
    .map(([path, init]) => ({ path, body: JSON.parse((init as { body: string }).body) }));

beforeEach(() => {
  current = culvert();
  turnedOn = false;
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/culvert" && init?.method === "PUT") {
      const body = JSON.parse(init.body!);
      current = {
        ...current,
        enabled: body.enabled ?? current.enabled,
        server_url: body.server_url ?? current.server_url,
      };
      return Promise.resolve({ ...current, feed_auth_turned_on: turnedOn });
    }
    if (init?.method === "POST") return Promise.resolve(current);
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
    expect(screen.getByRole("dialog", { name: "Turn on Culvert?" })).toBeInTheDocument();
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
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Use Culvert" })).toHaveAttribute("aria-checked", "false");
    expect(puts()).toHaveLength(0);
  });

  it("turns off with one request", async () => {
    current = culvert({ enabled: true }, "connected");
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: false } }]));
  });

  it("shows the status block when connected, with no address and no last-connected line", async () => {
    current = culvert({ enabled: true, identity_exists: true }, "connected");
    renderWithClient(<CulvertSettings />);
    const region = await screen.findByRole("status", { name: "Culvert connection" });
    expect(within(region).getByText("Connected")).toBeInTheDocument();
    expect(within(region).getByText(/relay is serving your feeds/i)).toBeInTheDocument();
    expect(within(region).queryByText(/Last connected/)).not.toBeInTheDocument();
    expect(screen.queryByText("Public address")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Copy address/i })).not.toBeInTheDocument();
    expect(screen.queryByTestId("culvert-address")).not.toBeInTheDocument();
  });

  it("shows no status block while Culvert is off", async () => {
    renderWithClient(<CulvertSettings />);
    await screen.findByRole("switch", { name: "Use Culvert" });
    expect(screen.queryByRole("status", { name: "Culvert connection" })).not.toBeInTheDocument();
  });

  it("shows last connected, the full state message and the rotation note when not connected", async () => {
    current = withStatus(
      { lastError: "expired", lastConnectedAt: "2026-05-01T10:00:00Z", rotationPending: true },
      "address_lost"
    );
    renderWithClient(<CulvertSettings />);
    const region = await screen.findByRole("status", { name: "Culvert connection" });
    expect(within(region).getByText("Address lost")).toBeInTheDocument();
    expect(within(region).getByText(/Last connected/)).toBeInTheDocument();
    expect(within(region).getByText(/Reset the address, then add your feeds again in your podcast apps\./)).toBeInTheDocument();
    expect(within(region).getByText("Last error: the relay dropped the address after it went unused.")).toBeInTheDocument();
    expect(within(region).getByText(/A secret rotation is waiting to be settled\. Audicle finishes it/)).toBeInTheDocument();
  });

  it("uses the full wording for every state that needs a reset", () => {
    expect(STATE_TEXT.secret_rejected.message).toMatch(/reset or a rotation was restored\. Reset the address to continue\. Every remote URL changes\.$/);
    expect(STATE_TEXT.in_use_elsewhere.message).toMatch(/Turn Culvert off on the other one, or reset the address here\.$/);
    expect(STATE_TEXT.address_lost.message).toMatch(/Audicle will not create a new one for you\. Reset the address/);
  });

  it("shows the last error while not connected", async () => {
    current = culvert(
      { enabled: true, status: { ...culvert().status, state: "offline", lastError: "http_502" } },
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
    expect(screen.getByRole("dialog", { name: "Change the relay server?" })).toHaveTextContent(
      "A different relay server needs a new address, so every remote feed URL changes. Podcast apps that use a remote URL stop updating until you add the feeds again.The old server forgets the old address on its own."
    );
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
    expect(await screen.findByRole("dialog", { name: "Change the relay server?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change server" }));
    await waitFor(() =>
      expect(puts().at(-1)).toEqual({ path: "/api/v1/culvert", body: { server_url: "https://other.example.com", confirm: true } })
    );
  });

  it("cancelling the server 409 popup leaves no raw error under the field", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((_path: string, init?: { method?: string }) =>
      init?.method === "PUT"
        ? Promise.reject(
            new ApiError(409, { error: "Move your address?", status: 409, details: { code: "relay_address_exists" } })
          )
        : Promise.resolve(current)
    );
    renderWithClient(<CulvertSettings />);
    fireEvent.change(await screen.findByLabelText("Relay server"), { target: { value: "https://other.example.com" } });
    await user.click(screen.getByRole("button", { name: "Save server" }));
    const dialog = await screen.findByRole("dialog", { name: "Change the relay server?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByText("Move your address?")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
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
    expect(screen.getByRole("note")).toHaveTextContent(
      "Culvert needs secret encryption to store its address. Set AUDICLE_MASTER_PASSPHRASE in the container environment and restart Audicle, then come back here. How to set it up"
    );
    expect(screen.getByRole("link", { name: "How to set it up" })).toHaveAttribute("href", SECRET_ENCRYPTION_DOCS_URL);
    fireEvent.click(toggle);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(puts()).toHaveLength(0);
  });

  it("uses the Mac wording in the Mac app", async () => {
    current = culvert({ crypto_ready: false });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) =>
      path === "/api/v1/setup/state" ? Promise.resolve({ is_mac_app: true }) : base(path, init)
    );
    renderWithClient(<CulvertSettings />);
    await screen.findByText(/Restart Audicle from the menu bar/);
    expect(screen.getByRole("note")).toHaveTextContent(
      "Secret encryption is not set up. Restart Audicle from the menu bar, or open Settings > System > Admin access to check encryption."
    );
    expect(screen.queryByText(/AUDICLE_MASTER_PASSPHRASE/)).not.toBeInTheDocument();
  });

  it("hides the encryption callout while Culvert is on, but still turns it off", async () => {
    current = culvert({ enabled: true, crypto_ready: false }, "address_lost");
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    const toggle = await screen.findByRole("switch", { name: "Use Culvert" });
    expect(screen.queryByRole("note")).not.toBeInTheDocument();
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

describe("Culvert settings: parity with the reference section", () => {
  it("shows the help text under the switch", async () => {
    renderWithClient(<CulvertSettings />);
    expect(
      await screen.findByText("Turning it off keeps your address. Remote URLs stop working until you turn it back on.")
    ).toBeInTheDocument();
  });

  it("opens the enable modal with its exact labels and confirms with one PUT", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    const dialog = screen.getByRole("dialog", { name: "Turn on Culvert?" });
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Turn on Culvert" }));
    await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { enabled: true } }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("tells the owner when turning on switched feed keys on, and not otherwise", async () => {
    turnedOn = true;
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert" }));
    expect(await screen.findByText("Feed keys were turned on. Local feed URLs now include a key.")).toBeInTheDocument();
  });

  it("clears the feed key notice when the owner changes anything else", async () => {
    turnedOn = true;
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert" }));
    const notice = "Feed keys were turned on. Local feed URLs now include a key.";
    expect(await screen.findByText(notice)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Relay server"), { target: { value: "https://other.example.com" } });
    expect(screen.queryByText(notice)).not.toBeInTheDocument();
  });

  it("omits the feed key notice when the backend did not turn them on", async () => {
    const user = userEvent.setup();
    renderWithClient(<CulvertSettings />);
    await user.click(await screen.findByRole("switch", { name: "Use Culvert" }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole("switch", { name: "Use Culvert" })).toHaveAttribute("aria-checked", "true"));
    expect(screen.queryByText(/Feed keys were turned on/)).not.toBeInTheDocument();
  });

  describe("address expiry", () => {
    const hours = (h: number) => new Date(Date.now() + h * 3_600_000 + 30_000).toISOString();

    it("shows the countdown while off with an address", async () => {
      current = culvert({ identity_exists: true, status: { ...culvert().status, expiresAt: hours(50) } });
      renderWithClient(<CulvertSettings />);
      const note = await screen.findByTestId("culvert-expiry");
      expect(note).toHaveTextContent(/^Culvert is off\. The relay keeps your address until .+\. About 2d 2h( 1m)? remaining\. Turn Culvert on before then to keep your remote URLs\.$/);
    });

    it("says so when the date has passed", async () => {
      current = culvert({ identity_exists: true, status: { ...culvert().status, expiresAt: hours(-2) } });
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByTestId("culvert-expiry")).toHaveTextContent(
        "Culvert is off. The recorded expiry date has passed. Turn it on to check whether your address still works."
      );
    });

    it("says so when the date is unknown", async () => {
      current = culvert({ identity_exists: true });
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByTestId("culvert-expiry")).toHaveTextContent(
        "Culvert is off. The expiry date is unknown. Turn it on to check whether your address still works."
      );
    });

    it("is absent without an address and while on", async () => {
      renderWithClient(<CulvertSettings />);
      await screen.findByRole("switch", { name: "Use Culvert" });
      expect(screen.queryByTestId("culvert-expiry")).not.toBeInTheDocument();
      cleanup();
      current = culvert({ enabled: true, identity_exists: true }, "connected");
      renderWithClient(<CulvertSettings />);
      await screen.findByText("Connected");
      expect(screen.queryByTestId("culvert-expiry")).not.toBeInTheDocument();
    });
  });

  describe("relay server", () => {
    it("disables Save server while unchanged and shows the help text", async () => {
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByRole("button", { name: "Save server" })).toBeDisabled();
      expect(
        screen.getByText("Changing to a different relay server creates a new address, so every remote URL changes.")
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Reset to default" })).toBeDisabled();
    });

    it("shows Saved after a save without an address", async () => {
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      fireEvent.change(await screen.findByLabelText("Relay server"), { target: { value: "https://other.example.com" } });
      await user.click(screen.getByRole("button", { name: "Save server" }));
      expect(await screen.findByText("Saved")).toBeInTheDocument();
    });

    it("cancelling the server change leaves the draft and sends nothing", async () => {
      current = culvert({ identity_exists: true });
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      const field = await screen.findByLabelText("Relay server");
      fireEvent.change(field, { target: { value: "https://other.example.com" } });
      await user.click(screen.getByRole("button", { name: "Save server" }));
      await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(field).toHaveValue("https://other.example.com");
      expect(puts()).toHaveLength(0);
    });

    it("resets to the default through its own confirmation", async () => {
      current = culvert({ server_url: "https://other.example.com", identity_exists: true });
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      await user.click(await screen.findByRole("button", { name: "Reset to default" }));
      const dialog = screen.getByRole("dialog", { name: "Reset the relay server to the default?" });
      expect(dialog).toHaveTextContent("The default relay server needs a new address, so every remote feed URL changes.");
      await user.click(within(dialog).getByRole("button", { name: "Reset server" }));
      await waitFor(() =>
        expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { server_url: DEFAULT_URL, confirm: true } }])
      );
    });

    it("keeps an unsaved draft when the reset-to-default confirmation is cancelled", async () => {
      current = culvert({ server_url: "https://other.example.com", identity_exists: true });
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      const field = await screen.findByLabelText("Relay server");
      fireEvent.change(field, { target: { value: "https://draft.example.com" } });
      await user.click(screen.getByRole("button", { name: "Reset to default" }));
      await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
      expect(field).toHaveValue("https://draft.example.com");
      expect(puts()).toHaveLength(0);
    });

    it("resets to the default straight away without an address", async () => {
      current = culvert({ server_url: "https://other.example.com" });
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      await user.click(await screen.findByRole("button", { name: "Reset to default" }));
      await waitFor(() => expect(puts()).toEqual([{ path: "/api/v1/culvert", body: { server_url: DEFAULT_URL } }]));
    });
  });

  describe("address controls", () => {
    it("is absent without an address", async () => {
      renderWithClient(<CulvertSettings />);
      await screen.findByRole("switch", { name: "Use Culvert" });
      expect(screen.queryByRole("heading", { name: "Address" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Reset address" })).not.toBeInTheDocument();
    });

    it("shows Reset address but no Rotate secret while off", async () => {
      current = culvert({ identity_exists: true });
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByRole("heading", { name: "Address" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Reset address" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Rotate secret" })).not.toBeInTheDocument();
      expect(
        screen.getByText(/Reset address creates a new address and changes every remote URL\. Rotate secret replaces/)
      ).toBeInTheDocument();
    });

    it("confirms a reset with the exact text, cancel leaves it alone, confirm posts", async () => {
      current = culvert({ enabled: true, identity_exists: true }, "connected");
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      await user.click(await screen.findByRole("button", { name: "Reset address" }));
      let dialog = screen.getByRole("dialog", { name: "Reset the Culvert address?" });
      expect(dialog).toHaveTextContent(
        "Every remote feed URL changes. Podcast apps that use a remote URL stop updating until you add the feeds again.Local feed URLs do not change."
      );
      expect(dialog).not.toHaveTextContent(/OPML/);
      await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(posts()).toEqual([]);
      await user.click(screen.getByRole("button", { name: "Reset address" }));
      dialog = screen.getByRole("dialog", { name: "Reset the Culvert address?" });
      await user.click(within(dialog).getByRole("button", { name: "Reset address" }));
      await waitFor(() => expect(posts()).toEqual(["/api/v1/culvert/reset?confirm=true"]));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    });

    it("rotates the secret only while connected", async () => {
      current = withStatus({}, "connected", { identity_exists: true });
      const user = userEvent.setup();
      renderWithClient(<CulvertSettings />);
      const rotate = await screen.findByRole("button", { name: "Rotate secret" });
      expect(rotate).toBeEnabled();
      await user.click(rotate);
      await waitFor(() => expect(posts()).toEqual(["/api/v1/culvert/rotate"]));
    });

    it("disables Rotate secret when not connected", async () => {
      current = withStatus({}, "offline", { identity_exists: true });
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByRole("button", { name: "Rotate secret" })).toBeDisabled();
    });

    it("shows Rotating secret... while a rotation runs", async () => {
      current = withStatus(
        { rotation: { status: "running", outcome: null, reason: null, requestedAt: "2026-05-01T10:00:00Z", finishedAt: null } },
        "connected",
        { identity_exists: true }
      );
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByRole("button", { name: "Rotating secret..." })).toBeDisabled();
      expect(screen.getByText("Rotating the secret...", { selector: "p" })).toBeInTheDocument();
    });

    it.each([
      [{ outcome: "rotated" as const, reason: null }, /Secret rotated .+\./],
      [{ outcome: "unknown" as const, reason: null }, /The relay may already hold the new secret\. The next connection settles it\./],
      [{ outcome: "not_connected" as const, reason: "not_running" }, /Not connected, so the secret was not changed\. Reason: Culvert is not running\./],
      [{ outcome: "failed" as const, reason: "timeout" }, /Could not rotate the secret\. The old one is still in use\. Reason: the relay did not answer in time\./],
    ])("shows the rotation outcome %#", async (done, text) => {
      current = withStatus(
        { rotation: { status: "done", requestedAt: "2026-05-01T10:00:00Z", finishedAt: "2026-05-01T10:01:00Z", ...done } },
        "connected",
        { identity_exists: true }
      );
      renderWithClient(<CulvertSettings />);
      expect(await screen.findByText(text)).toBeInTheDocument();
    });
  });
});
