import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { feedRow } from "../test/feedFixtures";
import Setup from "./Setup";

const { apiMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    status: number;
    detail: unknown;
    reason: string | null;
    constructor(status: number, reason: string | null) {
      super(reason ?? `HTTP ${status}`);
      this.status = status;
      this.reason = reason;
      this.detail = reason;
    }
  }
  return { apiMock: vi.fn(), ApiErrorMock };
});

vi.mock("../lib/api", () => ({ api: apiMock, ApiError: ApiErrorMock, readCsrf: () => null }));
vi.mock("../components/QrCode", () => ({ default: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }));
vi.mock("../components/ModelField", () => ({ default: () => <div>model field</div> }));
vi.mock("../components/VoicesWidget", () => ({ default: () => <div>voices widget</div> }));
vi.mock("../lib/auth", () => ({ useAuth: () => ({ refresh: vi.fn() }) }));

const allUndone = { password: false, ai_provider: false, voice: false, feed: false, feed_access: false };
let state: Record<string, unknown>;
let culvertOn = false;
let feedAccessError: Error | null = null;
const feedAccessReady = { password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true, feed: true } };

function setState(over: Record<string, unknown>) {
  state = { complete: false, password_set: false, token_required: false, is_mac_app: false, crypto_ready: true, key_source: "generated", steps: allUndone, ...over };
}

function renderSetup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/setup"]}>
        <Routes>
          <Route path="/" element={<h1>Home</h1>} />
          <Route path="/setup" element={<Setup />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

const culvertBody = () => ({
  enabled: culvertOn,
  server_url: "https://relay.test",
  default_server_url: "https://relay.test",
  identity_exists: false,
  crypto_ready: true,
  feed_auth_enabled: false,
  remote_base: null,
  status: { state: culvertOn ? "connected" : "disabled", lastError: null, lastConnectedAt: null },
});

beforeEach(() => {
  setState({});
  culvertOn = false;
  feedAccessError = null;
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/culvert") return Promise.resolve(culvertBody());
    if (path === "/api/v1/setup/feed-access" && init?.method === "PUT") {
      if (feedAccessError) return Promise.reject(feedAccessError);
      culvertOn = JSON.parse(init.body!).choice === "culvert";
      return Promise.resolve(state);
    }
    if (path === "/api/v1/setup/state") return Promise.resolve(state);
    if (path === "/api/v1/feeds") return Promise.resolve([feedRow("default", "My Feed", { is_default: true })]);
    if (path === "/api/v1/settings") return Promise.resolve({ values: {}, defaults: {}, allowlist: [], feed_url: "" });
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

const callsTo = (path: string) => apiMock.mock.calls.filter((c) => c[0] === path);

describe("Setup", () => {
  it("shows the token field only when required", async () => {
    renderSetup();
    await screen.findByRole("heading", { name: "Admin password" });
    expect(screen.queryByLabelText("Setup token")).not.toBeInTheDocument();
    cleanup();
    setState({ token_required: true });
    renderSetup();
    expect(await screen.findByLabelText("Setup token")).toBeInTheDocument();
    expect(screen.getByText(/AUDICLE_SETUP_TOKEN/)).toBeInTheDocument();
  });

  it("sends the token header with the password", async () => {
    setState({ token_required: true });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("Setup token"), "tok123");
    await user.type(screen.getByLabelText(/Password \(minimum/), "longpassword");
    await user.click(screen.getByRole("button", { name: "Set password" }));
    await waitFor(() => expect(callsTo("/api/v1/auth/password")).toHaveLength(1));
    expect(callsTo("/api/v1/auth/password")[0][1].headers).toEqual({ "X-Audicle-Setup-Token": "tok123" });
  });

  it.each([
    [403, "setup token required"],
    [423, "account locked until later"],
  ])("shows the server message for %i", async (status, message) => {
    setState({ token_required: true });
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/setup/state") return Promise.resolve(state);
      if (path === "/api/v1/auth/password") return Promise.reject(new ApiErrorMock(status, message));
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText(/Password \(minimum/), "longpassword");
    await user.click(screen.getByRole("button", { name: "Set password" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });

  it("resumes at the first undone step and marks done steps", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true } });
    renderSetup();
    expect(await screen.findByRole("heading", { name: "Voice" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /1\. Admin password \(done\)/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /2\. AI provider \(done\)/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /3\. Voice$/ })).toBeInTheDocument();
  });

  it("skips a step and moves focus to the next heading", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true } });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "AI provider" });
    await user.click(screen.getByRole("button", { name: "Do this later in Settings" }));
    const heading = await screen.findByRole("heading", { name: "Voice" });
    expect(heading).toHaveFocus();
  });

  it("offers the three feed access choices", async () => {
    setState(feedAccessReady);
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    expect(screen.getByRole("radio", { name: /Culvert relay/ })).toBeInTheDocument();
  });

  it("stores the Culvert choice with one call and shows the connection status", async () => {
    setState(feedAccessReady);
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Culvert relay/ }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert and continue" }));
    await waitFor(() => expect(callsTo("/api/v1/setup/feed-access")).toHaveLength(1));
    const puts = apiMock.mock.calls.filter((c) => c[1]?.method === "PUT").map((c) => [c[0], c[1].body]);
    expect(puts).toEqual([["/api/v1/setup/feed-access", JSON.stringify({ choice: "culvert" })]]);
    expect(await screen.findByText("Connected")).toBeInTheDocument();
  });

  it("shows the server error when the Culvert choice is refused", async () => {
    setState(feedAccessReady);
    feedAccessError = new ApiErrorMock(400, "relay server not valid");
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Culvert relay/ }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert and continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("relay server not valid");
  });

  it("shows the privacy notice before anything is enabled and sends nothing until it is confirmed", async () => {
    setState(feedAccessReady);
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    expect(screen.queryByText(/becomes public through the Culvert relay/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Culvert relay/ }));
    expect(await screen.findByText(/becomes public through the Culvert relay/)).toBeInTheDocument();
    expect(screen.getByText(/The official relay keeps no copy/)).toBeInTheDocument();
    expect(screen.getByText(/Feed keys will be turned on/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "acceptable use policy" })).toBeInTheDocument();
    expect(apiMock.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Turn on Culvert and continue" }));
    await waitFor(() => expect(callsTo("/api/v1/setup/feed-access")).toHaveLength(1));
  });

  it("names another relay's operator in the notice and omits the feed keys line when keys are on", async () => {
    setState(feedAccessReady);
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/culvert")
        return Promise.resolve({ ...culvertBody(), server_url: "https://other.test", feed_auth_enabled: true });
      if (path === "/api/v1/setup/state") return Promise.resolve(state);
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Culvert relay/ }));
    expect(await screen.findByText(/run by someone else/)).toBeInTheDocument();
    expect(screen.queryByText(/Feed keys will be turned on/)).not.toBeInTheDocument();
  });

  it("needs no confirmation for the local choice", async () => {
    setState(feedAccessReady);
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Local network only/ }));
    expect(screen.queryByText(/becomes public through the Culvert relay/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Turn on Culvert and continue" })).not.toBeInTheDocument();
  });

  it("disables the Culvert choice with the encryption hint when no key is set up", async () => {
    setState({ ...feedAccessReady, crypto_ready: false, key_source: "none" });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    const radio = screen.getByRole("radio", { name: /Culvert relay/ });
    expect(radio).toBeDisabled();
    const hint = screen.getByText(/Needs secret encryption/);
    expect(hint).toHaveTextContent("AUDICLE_MASTER_PASSPHRASE");
    expect(hint.closest("label")).toBeNull();
    expect(radio).toHaveAccessibleDescription(/Needs secret encryption/);
    await user.click(radio);
    expect(screen.queryByText(/becomes public through the Culvert relay/)).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Local network only/ })).toBeEnabled();
  });

  it("shows the server's encryption refusal", async () => {
    setState(feedAccessReady);
    feedAccessError = new ApiErrorMock(409, "Secret encryption must be set up before saving the Culvert address.");
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Culvert relay/ }));
    await user.click(screen.getByRole("button", { name: "Turn on Culvert and continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Secret encryption must be set up");
  });

  it("puts the feed access choice", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true, feed: true } });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Feed access" });
    await user.click(screen.getByRole("radio", { name: /Local network only/ }));
    await user.click(screen.getByRole("button", { name: "Save choice" }));
    await waitFor(() => expect(callsTo("/api/v1/setup/feed-access")).toHaveLength(1));
    expect(apiMock.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(1);
    expect(callsTo("/api/v1/setup/feed-access")[0][1]).toMatchObject({
      method: "PUT",
      body: JSON.stringify({ choice: "local_only" }),
    });
  });

  it("shows the URL and QR on the last screen and completes setup", async () => {
    setState({
      password_set: true,
      steps: { password: true, ai_provider: true, voice: true, feed: true, feed_access: true },
    });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "All set" });
    expect(await screen.findByText("https://feeds.test/default.xml")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /QR code for My Feed/ }));
    expect(screen.getByRole("img", { name: /QR code of the feed URL/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open Audicle" }));
    await waitFor(() => expect(callsTo("/api/v1/setup/complete")).toHaveLength(1));
    expect(callsTo("/api/v1/setup/complete")[0][1]).toMatchObject({ method: "POST" });
  });

  it("shows the local and remote URLs on the last screen", async () => {
    setState({ password_set: true, steps: { password: true, ai_provider: true, voice: true, feed: true, feed_access: true } });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: unknown) =>
      path === "/api/v1/feeds"
        ? Promise.resolve([feedRow("default", "My Feed", { is_default: true, remote_feed_url: "https://remote.test/default.xml" })])
        : base(path, init)
    );
    renderSetup();
    expect(await screen.findByRole("button", { name: "Copy remote feed URL for My Feed" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy local feed URL for My Feed" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "QR code for remote My Feed" })).toBeInTheDocument();
  });

  it("lets open mode continue without a password and finish", async () => {
    const user = userEvent.setup();
    renderSetup();
    expect(await screen.findByText(/anyone who can reach this app/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /3\. Voice/ })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Continue without a password" }));
    expect(await screen.findByRole("heading", { name: "AI provider" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /3\. Voice/ })).toBeEnabled();
  });

  it("hides continue without a password when a token is required", async () => {
    setState({ token_required: true });
    renderSetup();
    await screen.findByLabelText("Setup token");
    expect(screen.queryByRole("button", { name: "Continue without a password" })).not.toBeInTheDocument();
  });

  it("redirects home when setup is complete", async () => {
    setState({ complete: true, password_set: true, steps: { ...allUndone, password: true } });
    renderSetup();
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
  });
});
