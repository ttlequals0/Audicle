import { Fragment, StrictMode } from "react";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { feedRow } from "../test/feedFixtures";
import Setup from "./Setup";
import KeyStep from "../components/setup/KeyStep";

const { refreshMock, apiMock, postFormMock, ApiErrorMock } = vi.hoisted(() => {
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
  return { apiMock: vi.fn(), postFormMock: vi.fn(), refreshMock: vi.fn(), ApiErrorMock };
});

vi.mock("../lib/api", () => ({ api: apiMock, postForm: postFormMock, ApiError: ApiErrorMock, readCsrf: () => null }));
vi.mock("../components/QrCode", () => ({ default: ({ label }: { label: string }) => <div role="img" aria-label={label} /> }));
vi.mock("../components/ModelField", () => ({ default: () => <div>model field</div> }));
vi.mock("../components/VoicesWidget", () => ({ default: () => <div>voices widget</div> }));
vi.mock("../lib/auth", () => ({ useAuth: () => ({ refresh: refreshMock }) }));

const allUndone = { password: false, ai_provider: false, voice: false, feed: false, feed_access: false };
let state: Record<string, unknown>;
let culvertOn = false;
let slots: Record<string, unknown>[] = [];
let settingsBody: Record<string, unknown> = { values: {}, defaults: {}, allowlist: [], feed_url: "" };
let feedAccessError: Error | null = null;
let keyError: Error | null = null;
const SECRET = "k3y-Zm9vYmFyYmF6cXV4LXRlc3Qta2V5LXZhbHVlLTAxMjM0NTY3ODk";
const feedAccessReady = { password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true, feed: true } };

function setState(over: Record<string, unknown>) {
  state = { complete: false, password_set: false, token_required: false, is_mac_app: false, crypto_ready: true, key_source: "generated", key_acknowledged: true, steps: allUndone, ...over };
}

let lastClient: QueryClient;

function renderSetup(strict = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  lastClient = client;
  const Mode = strict ? StrictMode : Fragment;
  render(
    <Mode>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/setup"]}>
          <Routes>
            <Route path="/" element={<h1>Home</h1>} />
            <Route path="/setup" element={<Setup />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </Mode>
  );
}

const culvertBody = () => ({
  enabled: culvertOn,
  server_url: "https://relay.test",
  default_server_url: "https://relay.test",
  identity_exists: false,
  crypto_ready: true,
  feed_auth_enabled: false,
  status: { state: culvertOn ? "connected" : "disabled", lastError: null, lastConnectedAt: null },
});

beforeEach(() => {
  setState({});
  culvertOn = false;
  slots = [];
  settingsBody = { values: {}, defaults: {}, allowlist: [], feed_url: "" };
  feedAccessError = null;
  keyError = null;
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/culvert") return Promise.resolve(culvertBody());
    if (path === "/api/v1/setup/feed-access" && init?.method === "PUT") {
      if (feedAccessError) return Promise.reject(feedAccessError);
      culvertOn = JSON.parse(init.body!).choice === "culvert";
      return Promise.resolve(state);
    }
    if (path === "/api/v1/setup/encryption-key") return keyError ? Promise.reject(keyError) : Promise.resolve({ key: SECRET });
    if (path === "/api/v1/setup/encryption-key/acknowledge") return Promise.resolve({ key_acknowledged: true });
    if (path === "/api/v1/setup/state") return Promise.resolve(state);
    if (path === "/api/v1/feeds") return Promise.resolve([feedRow("default", "My Feed", { is_default: true })]);
    if (path === "/api/v1/settings") return Promise.resolve(settingsBody);
    if (path === "/api/v1/reference/slots") return Promise.resolve(slots);
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

const callsTo = (path: string) => apiMock.mock.calls.filter((c) => c[0] === path);

describe("Setup", () => {
  it("refreshes the auth status each time the setup state is read, without looping", async () => {
    refreshMock.mockClear();
    renderSetup();
    await screen.findByRole("heading", { name: "Admin password" });
    await waitFor(() => expect(refreshMock).toHaveBeenCalledTimes(1));
    await act(() => lastClient.invalidateQueries({ queryKey: ["setup-state"] }));
    await waitFor(() => expect(refreshMock).toHaveBeenCalledTimes(2));
  });

  it("shows the token field only when required", async () => {
    renderSetup();
    await screen.findByRole("heading", { name: "Admin password" });
    expect(screen.queryByLabelText("Setup token")).not.toBeInTheDocument();
    cleanup();
    setState({ token_required: true });
    renderSetup();
    expect(await screen.findByLabelText("Setup token")).toHaveAttribute("type", "password");
    expect(screen.queryByRole("button", { name: "Continue without a password" })).not.toBeInTheDocument();
    expect(screen.getByText(/AUDICLE_SETUP_TOKEN/)).toBeInTheDocument();
  });

  it("sends the token header with the password", async () => {
    setState({ token_required: true });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("Setup token"), "tok123");
    await user.type(screen.getByLabelText(/Password \(minimum/), "longpassword");
    await user.type(screen.getByLabelText("Confirm password"), "longpassword");
    await user.click(screen.getByRole("button", { name: "Set password" }));
    await waitFor(() => expect(callsTo("/api/v1/auth/password")).toHaveLength(1));
    expect(callsTo("/api/v1/auth/password")[0][1].headers).toEqual({ "X-Audicle-Setup-Token": "tok123" });
  });

  it("submits the password with Enter typed in the setup token field", async () => {
    setState({ token_required: true });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText(/Password \(minimum/), "longpassword");
    await user.type(screen.getByLabelText("Confirm password"), "longpassword");
    await user.type(screen.getByLabelText("Setup token"), "tok123{Enter}");
    await waitFor(() => expect(callsTo("/api/v1/auth/password")).toHaveLength(1));
    expect(callsTo("/api/v1/auth/password")[0][1].headers).toEqual({ "X-Audicle-Setup-Token": "tok123" });
  });

  it("submits the password with Enter", async () => {
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText(/Password \(minimum/), "longpassword");
    await user.type(screen.getByLabelText("Confirm password"), "longpassword{Enter}");
    await waitFor(() => expect(callsTo("/api/v1/auth/password")).toHaveLength(1));
  });

  it("keeps Set password disabled while the confirm field differs and shows the mismatch", async () => {
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText(/Password \(minimum/), "longpassword");
    const confirm = screen.getByLabelText("Confirm password");
    expect(confirm).toHaveAttribute("autocomplete", "new-password");
    expect(screen.queryByText("Passwords do not match.")).not.toBeInTheDocument();
    await user.type(confirm, "longpass");
    const msg = screen.getByText("Passwords do not match.");
    expect(confirm).toHaveAttribute("aria-invalid", "true");
    expect(confirm).toHaveAttribute("aria-describedby", msg.id);
    expect(screen.getByRole("button", { name: "Set password" })).toBeDisabled();
    await user.type(confirm, "word");
    expect(screen.queryByText("Passwords do not match.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Set password" })).toBeEnabled();
  });

  it("shows no mismatch while only the confirm field is filled", async () => {
    const user = userEvent.setup();
    renderSetup();
    const confirm = await screen.findByLabelText("Confirm password");
    await user.type(confirm, "longpassword");
    expect(screen.queryByText("Passwords do not match.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Set password" })).toBeDisabled();
    await user.type(screen.getByLabelText(/Password \(minimum/), "different1");
    expect(screen.getByText("Passwords do not match.")).toBeInTheDocument();
  });

  describe("voice step", () => {
    const voiceState = (voice: boolean) =>
      setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice } });
    const slot = (label: string | null) => ({ slot: 1, filled: true, label, duration_secs: 5 });
    const hint = "Give the voice a name to continue.";
    const user = userEvent.setup();

    it("opens on the voice step after a reload with an unnamed clip, with the hint", async () => {
      voiceState(false);
      slots = [slot(null)];
      renderSetup();
      expect(await screen.findByRole("heading", { name: "Voice" })).toBeInTheDocument();
      expect(await screen.findByText(hint)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Do this later in Settings" })).toBeInTheDocument();
    });

    it("reads Continue once the server reports the voice done", async () => {
      voiceState(true);
      slots = [slot("Narrator")];
      renderSetup();
      await user.click(await screen.findByRole("button", { name: /3\. Voice/ }));
      expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
      expect(screen.queryByText(hint)).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: /3\. Voice \(done\)/ })).toBeInTheDocument();
    });

    it("shows no hint and offers to skip while no clip is loaded", async () => {
      voiceState(false);
      renderSetup();
      expect(await screen.findByRole("button", { name: "Do this later in Settings" })).toBeInTheDocument();
      expect(screen.queryByText(hint)).not.toBeInTheDocument();
    });

    it("does not fetch slots or settings on the password step", async () => {
      renderSetup();
      await screen.findByLabelText(/Password \(minimum/);
      expect(callsTo("/api/v1/reference/slots")).toHaveLength(0);
      expect(callsTo("/api/v1/settings")).toHaveLength(0);
    });
  });

  it("offers the artwork upload in the feed step and sends the file to the default feed", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true } });
    postFormMock.mockResolvedValue(feedRow("default", "My Feed", { is_default: true }));
    const user = userEvent.setup();
    renderSetup();
    await screen.findByLabelText("Artwork URL (optional)");
    const input = await screen.findByLabelText("Upload image");
    expect(input).toHaveAttribute("accept", "image/jpeg,image/png");
    expect(screen.getByText(/JPEG or PNG, at least 600 px/)).toBeInTheDocument();
    await user.upload(input, new File(["x"], "cover.png", { type: "image/png" }));
    await waitFor(() => expect(postFormMock).toHaveBeenCalledTimes(1));
    expect(postFormMock.mock.calls[0][0]).toBe("/api/v1/feeds/default/artwork");
    expect(await screen.findByText("Image uploaded")).toBeInTheDocument();
  });

  it("saves the AI provider with Enter in a text field", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true } });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("API key"), "sk-test{Enter}");
    await waitFor(() => expect(callsTo("/api/v1/settings").filter((c) => c[1]?.method === "PUT")).toHaveLength(1));
  });

  it("says what is missing when the provider saves but the step is still not done", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true } });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("API key"), "sk-test{Enter}");
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(await screen.findByText("Choose a model to finish this step.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("API key"), "x");
    expect(screen.queryByText("Choose a model to finish this step.")).not.toBeInTheDocument();
  });

  it.each([
    ["openai-compatible", "Add the base URL to finish this step."],
    ["ollama", "Add the base URL to finish this step."],
    ["anthropic", "Add the API key to finish this step."],
    ["openrouter", "Add the API key to finish this step."],
  ])("names what %s still needs when the saved provider leaves the step unfinished", async (provider, hint) => {
    setState({ password_set: true, steps: { ...allUndone, password: true } });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string }) =>
      path === "/api/v1/settings" && !init?.method
        ? Promise.resolve({ values: { LLM_PROVIDER: provider, LLM_MODEL: "m" }, defaults: {}, allowlist: [], feed_url: "" })
        : base(path, init)
    );
    const user = userEvent.setup();
    renderSetup();
    await user.click(await screen.findByRole("button", { name: "Save provider" }));
    expect(await screen.findByText(hint)).toBeInTheDocument();
  });

  it("shows no missing-piece line when the saved provider completes the step", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true } });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/api/v1/settings" && init?.method === "PUT") {
        setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true } });
      }
      return base(path, init);
    });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("API key"), "sk-test{Enter}");
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: /2\. AI provider \(done\)/ })).toBeInTheDocument());
    expect(screen.queryByText(/to finish this step/)).not.toBeInTheDocument();
  });

  it("saves the feed with Enter in a text field", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true } });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("Title"), " 2{Enter}");
    await waitFor(() => expect(callsTo("/api/v1/feeds/default").filter((c) => c[1]?.method === "PATCH")).toHaveLength(1));
  });

  it("sends the feed save for an artwork URL without a scheme and lets the server judge it", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true } });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("Artwork URL (optional)"), "example.com/cover.png");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    await waitFor(() => expect(callsTo("/api/v1/feeds/default").filter((c) => c[1]?.method === "PATCH")).toHaveLength(1));
    expect(JSON.parse(callsTo("/api/v1/feeds/default")[0][1].body)).toEqual({ artwork_url: "example.com/cover.png" });
  });

  it("shows the server's message when the artwork URL is refused", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true, voice: true } });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string }) =>
      init?.method === "PATCH" ? Promise.reject(new ApiErrorMock(400, "Artwork URL must be an absolute http or https URL with a host.")) : base(path, init)
    );
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText("Artwork URL (optional)"), "example.com/cover.png");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Artwork URL must be an absolute http or https URL with a host.");
  });

  it.each([
    [403, "Setup token is missing or incorrect."],
    [423, "Account locked until later."],
  ])("shows the server message for %i", async (status, message) => {
    setState({ token_required: true });
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/setup/state") return Promise.resolve(state);
      if (path === "/api/v1/auth/password") return Promise.reject(new ApiErrorMock(status, message));
      if (path === "/api/v1/reference/slots") return Promise.resolve([]);
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    renderSetup();
    await user.type(await screen.findByLabelText(/Password \(minimum/), "longpassword");
    await user.type(screen.getByLabelText("Confirm password"), "longpassword");
    expect(screen.getByRole("button", { name: "Set password" })).toBeDisabled();
    await user.type(screen.getByLabelText("Setup token"), "tok123");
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

  it("renders each step label as one text run so the flex button keeps the space before (done)", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true } });
    renderSetup();
    await screen.findByRole("heading", { name: "Voice" });
    const done = screen.getByRole("button", { name: /1\. Admin password \(done\)/ });
    expect(done.childElementCount).toBe(1);
    expect(done.firstElementChild).toHaveTextContent("1. Admin password (done)");
  });

  it("does not scroll the page on first render", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true } });
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    renderSetup();
    await screen.findByRole("heading", { name: "Voice" });
    expect(scrollIntoView).not.toHaveBeenCalled();
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  it("scrolls the new current step into view when the step changes in the session", async () => {
    setState({ password_set: true, steps: { ...allUndone, password: true, ai_provider: true } });
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "Voice" });
    await user.click(screen.getByRole("button", { name: "Do this later in Settings" }));
    await screen.findByRole("heading", { name: "Feed" });
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.contexts[0]).toBe(screen.getByRole("button", { name: /4\. Feed/ }));
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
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
      if (path === "/api/v1/reference/slots") return Promise.resolve([]);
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

  it("shows the first-episode guidance on the last screen and completes setup", async () => {
    setState({
      password_set: true,
      steps: { password: true, ai_provider: true, voice: true, feed: true, feed_access: true },
    });
    const user = userEvent.setup();
    renderSetup();
    await screen.findByRole("heading", { name: "All set" });
    expect(screen.getByText("Setup is finished. Create your first episode on the Home page.")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Most podcast apps reject a feed that has no episodes. After the first episode is ready, add the feed to your podcast app from the Feed page."
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Copy URL/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /QR code/ })).not.toBeInTheDocument();
    expect(callsTo("/api/v1/feeds")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Open Audicle" }));
    await waitFor(() => expect(callsTo("/api/v1/setup/complete")).toHaveLength(1));
    expect(callsTo("/api/v1/setup/complete")[0][1]).toMatchObject({ method: "POST" });
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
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

  it("redirects home when setup is complete", async () => {
    setState({ complete: true, password_set: true, steps: { ...allUndone, password: true } });
    renderSetup();
    expect(await screen.findByRole("heading", { name: "Home" })).toBeInTheDocument();
  });

  describe("encryption key step", () => {
    const keyReady = { ...feedAccessReady, key_acknowledged: false, steps: { ...feedAccessReady.steps, feed_access: true } };

    beforeEach(() => localStorage.clear());

    it.each([
      ["acknowledged", { key_acknowledged: true }],
      ["from the environment", { key_source: "env" }],
      ["missing", { key_source: "none", crypto_ready: false }],
    ])("is skipped when the key is %s", async (_label, over) => {
      setState({ ...keyReady, ...over });
      renderSetup();
      await screen.findByRole("heading", { name: "All set" });
      expect(screen.queryByRole("heading", { name: "Save your encryption key" })).not.toBeInTheDocument();
      expect(callsTo("/api/v1/setup/encryption-key")).toHaveLength(0);
    });

    it("requests the key once when the step mounts", async () => {
      setState(keyReady);
      renderSetup();
      await screen.findByRole("textbox", { name: "Encryption key" });
      expect(callsTo("/api/v1/setup/encryption-key")).toHaveLength(1);
    });

    it("requests the key once when the step mounts in development StrictMode", async () => {
      setState(keyReady);
      renderSetup(true);
      await screen.findByRole("textbox", { name: "Encryption key" });
      expect(callsTo("/api/v1/setup/encryption-key")).toHaveLength(1);
    });

    it("shows the key and keeps Continue disabled until the tick is set", async () => {
      setState(keyReady);
      const user = userEvent.setup();
      renderSetup();
      await screen.findByRole("heading", { name: "Save your encryption key" });
      expect(await screen.findByRole("textbox", { name: "Encryption key" })).toHaveTextContent(SECRET);
      expect(screen.getByText(/encrypt the API keys, cookie jars, and Culvert address it saves/)).toBeInTheDocument();
      expect(screen.getByText(".encryption_key")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "How to set it up" })).toHaveAttribute("href", expect.stringContaining("secret-encryption.md"));
      expect(screen.getByRole("link", { name: "What losing the key means" })).toHaveAttribute("href", expect.stringContaining("#losing-the-key"));
      const next = screen.getByRole("button", { name: "Continue" });
      expect(next).toBeDisabled();
      await user.click(screen.getByRole("checkbox", { name: "I saved this key" }));
      expect(next).toBeEnabled();
      await user.click(next);
      await screen.findByRole("heading", { name: "All set" });
      expect(callsTo("/api/v1/setup/encryption-key/acknowledge")[0][1]).toMatchObject({ method: "POST" });
    });

    it("copies the key and reports a failed copy", async () => {
      setState(keyReady);
      const user = userEvent.setup();
      const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
      renderSetup();
      await screen.findByRole("textbox", { name: "Encryption key" });
      await user.click(screen.getByRole("button", { name: "Copy key" }));
      expect(writeText).toHaveBeenCalledWith(SECRET);
      expect(await screen.findByText("Key copied", { selector: '[role="status"]' })).toBeInTheDocument();
      writeText.mockRejectedValue(new Error("blocked"));
      await user.click(screen.getByRole("button", { name: /Copied|Copy key/ }));
      expect(await screen.findByText("Could not copy the key.")).toBeInTheDocument();
    });

    it("removes the key from the page once the step is left and stores it nowhere", async () => {
      setState(keyReady);
      const user = userEvent.setup();
      renderSetup();
      await screen.findByRole("textbox", { name: "Encryption key" });
      expect(document.title).not.toContain(SECRET);
      await user.click(screen.getByRole("button", { name: "Back" }));
      await screen.findByRole("heading", { name: "Feed access" });
      expect(document.body.textContent).not.toContain(SECRET);
      expect(JSON.stringify({ ...localStorage })).not.toContain(SECRET);
      expect(JSON.stringify({ ...sessionStorage })).not.toContain(SECRET);
      expect(window.location.href).not.toContain(SECRET);
    });

    it("does not ask for the key before a password exists and offers the password step", async () => {
      const onGoToPassword = vi.fn();
      const client = new QueryClient();
      render(
        <QueryClientProvider client={client}>
          <KeyStep passwordSet={false} isMacApp={false} onNext={vi.fn()} onGoToPassword={onGoToPassword} />
        </QueryClientProvider>
      );
      expect(screen.getByRole("alert")).toHaveTextContent("Set the admin password before viewing the encryption key.");
      expect(callsTo("/api/v1/setup/encryption-key")).toHaveLength(0);
      expect(screen.queryByRole("checkbox", { name: "I saved this key" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Continue" })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
      expect(screen.queryByText(/Settings will keep a reminder/)).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Skip for now" })).toBeInTheDocument();
      await userEvent.setup().click(screen.getByRole("button", { name: "Go to Admin password" }));
      expect(onGoToPassword).toHaveBeenCalledTimes(1);
    });

    it("always offers Skip for now with a note, and skipping acknowledges nothing", async () => {
      setState(keyReady);
      const user = userEvent.setup();
      renderSetup();
      await screen.findByRole("textbox", { name: "Encryption key" });
      expect(screen.getByText("Settings will keep a reminder until you confirm the key.")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Skip for now" }));
      await screen.findByRole("heading", { name: "All set" });
      expect(callsTo("/api/v1/setup/encryption-key/acknowledge")).toHaveLength(0);
    });

    it("shows a load failure with Try again, and Skip for now acknowledges nothing", async () => {
      setState(keyReady);
      keyError = new ApiErrorMock(500, "boom");
      const user = userEvent.setup();
      renderSetup();
      expect(await screen.findByRole("alert")).toHaveTextContent("boom");
      expect(screen.getByRole("checkbox", { name: "I saved this key" })).toBeDisabled();
      keyError = null;
      await user.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByRole("textbox", { name: "Encryption key" })).toHaveTextContent(SECRET);
      cleanup();
      keyError = new ApiErrorMock(500, "boom");
      renderSetup();
      await user.click(await screen.findByRole("button", { name: "Skip for now" }));
      await screen.findByRole("heading", { name: "All set" });
      expect(callsTo("/api/v1/setup/encryption-key/acknowledge")).toHaveLength(0);
    });

    it("uses the Mac wording in the Mac app", async () => {
      setState({ ...keyReady, is_mac_app: true });
      renderSetup();
      await screen.findByRole("textbox", { name: "Encryption key" });
      expect(screen.getByText(/A copy is kept in your Audicle data folder\./)).toBeInTheDocument();
      expect(screen.queryByText(".encryption_key")).not.toBeInTheDocument();
    });
  });
});
