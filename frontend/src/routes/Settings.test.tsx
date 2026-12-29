import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import SettingsRoute from "./Settings";
import { AuthProvider } from "../lib/auth";
import { ApiError } from "../lib/api";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

// Covered by UpdateStatusPanel.test.tsx; this file's api mock answers unknown paths with other payloads.
vi.mock("../components/UpdateStatusPanel", () => ({ default: () => null }));
vi.mock("../lib/api", () => ({
  api: apiMock,
  postForm: vi.fn(),
  readCsrf: vi.fn(() => null),
  ApiError: class ApiError extends Error {
    status = 500;
    detail = "";
  },
}));

const settingKey = "LLM_TIMEOUT_SECONDS";
const settings = {
  allowlist: [settingKey],
  values: {},
  defaults: { [settingKey]: 60 },
  feed_url: "",
};

const systemStatus = {
  version: "9.9.9",
  uptime_seconds: 3700,
  llm: { configured: false, provider: null, model: null, last_call: null },
  tts: {
    backend: "wrapper",
    configured: true,
    available: true,
    degraded: false,
    probed: true,
    detail: null,
    model_loaded: true,
    reference_loaded: true,
    device: "cuda",
    checked_at: "2026-05-01T12:00:00Z",
    last_job: null,
  },
  culvert: { enabled: false, status: null },
};

let sidecarOnline = false;
let secretNote: string | null = null;

function sidecarState(available: boolean) {
  return {
    available,
    values: {},
    defaults: available ? { RENDER_NAV_TIMEOUT_MS: 12000 } : {},
    pending: false,
    secret_note: secretNote,
  };
}

function createClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false } },
  });
}

function renderSettings(client = createClient(), category = "services") {
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/settings?category=${category}`]}>
        <SettingsRoute />
      </MemoryRouter>
    </QueryClientProvider>
  );
  return client;
}

const scrollIntoView = vi.fn();

beforeEach(() => {
  localStorage.clear();
  scrollIntoView.mockClear();
  Element.prototype.scrollIntoView = scrollIntoView;
  sidecarOnline = false;
  secretNote = null;
  apiMock.mockImplementation((path: string, options?: RequestInit) => {
    if (options?.method === "PUT" && path === "/api/v1/settings") {
      return Promise.resolve(settings);
    }
    if (path === "/api/v1/settings") return Promise.resolve(settings);
    if (path === "/api/v1/settings/sidecars") {
      const state = sidecarState(sidecarOnline);
      return Promise.resolve({ render: state, tts_wrapper: state });
    }
    if (path === "/api/v1/prompt") return Promise.resolve({ prompt: "" });
    if (path === "/api/v1/corrections") return Promise.resolve({});
    if (path === "/api/v1/source-fallbacks") {
      return Promise.resolve({ default_proxy: "", min_chars: 0, rules: [], available_proxies: [], builtin: [] });
    }
    if (path === "/api/v1/settings/ocr/languages") return Promise.resolve({ languages: ["en"], default: "en" });
    if (path === "/api/v1/tts/models") return Promise.resolve({ active: null, models: [] });
    if (path.startsWith("/api/v1/jobs")) return Promise.resolve([]);
    if (path === "/health/live") return Promise.resolve({ version: "test", uptime_seconds: 0 });
    if (path === "/api/v1/system/status") return Promise.resolve(systemStatus);
    if (path === "/api/v1/reference/slots" || path === "/api/v1/feeds") return Promise.resolve([]);
    if (path === "/api/v1/feed-rules") return Promise.resolve({ rules: [] });
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("SettingsRoute saves", () => {
  it("never sends CULVERT keys through the generic settings form", async () => {
    const user = userEvent.setup();
    const withCulvert = {
      ...settings,
      allowlist: [settingKey, "CULVERT_ENABLED", "CULVERT_SERVER_URL"],
      values: { CULVERT_ENABLED: "true", CULVERT_SERVER_URL: "https://relay.example.com" },
    };
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) =>
      path === "/api/v1/settings" ? Promise.resolve(withCulvert) : base(path, options)
    );
    renderSettings();
    fireEvent.change(await screen.findByLabelText("LLM timeout (seconds)"), { target: { value: "75" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/settings", expect.objectContaining({ method: "PUT" }))
    );
    const put = apiMock.mock.calls.find(([, o]) => (o as RequestInit | undefined)?.method === "PUT")!;
    const body = JSON.parse((put[1] as { body: string }).body);
    expect(Object.keys(body).some((k) => k.startsWith("CULVERT_"))).toBe(false);
    expect(body.LLM_TIMEOUT_SECONDS).toBeDefined();
  });

  it("shows an error instead of treating an empty numeric setting as saved", async () => {
    const user = userEvent.setup();
    renderSettings();

    const field = await screen.findByLabelText("LLM timeout (seconds)");
    fireEvent.change(field, { target: { value: "" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("must contain a number");
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/settings", expect.objectContaining({ method: "PUT" }));

    fireEvent.change(field, { target: { value: "60" } });
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
  });

  it("keeps edits made during a save dirty until a later save", async () => {
    const user = userEvent.setup();
    let resolveSave!: (value: typeof settings) => void;
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings" && options?.method === "PUT") {
        return new Promise((resolve) => { resolveSave = resolve; });
      }
      if (path === "/api/v1/settings") return Promise.resolve(settings);
      if (path === "/api/v1/system/status") return Promise.resolve(systemStatus);
      if (path === "/api/v1/prompt") return Promise.resolve({ prompt: "" });
      if (path === "/api/v1/corrections") return Promise.resolve({});
      if (path === "/api/v1/source-fallbacks") return Promise.resolve({ default_proxy: "", min_chars: 0, rules: [], available_proxies: [], builtin: [] });
      if (path === "/api/v1/settings/ocr/languages") return Promise.resolve({ languages: ["en"], default: "en" });
      if (path === "/api/v1/tts/models") return Promise.resolve({ active: null, models: [] });
      if (path.startsWith("/api/v1/jobs")) return Promise.resolve([]);
      if (path === "/api/v1/feeds") return Promise.resolve([]);
      if (path === "/api/v1/feed-rules") return Promise.resolve({ rules: [] });
      return Promise.resolve({});
    });
    renderSettings();

    const field = await screen.findByLabelText("LLM timeout (seconds)");
    fireEvent.change(field, { target: { value: "10" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(resolveSave).toBeDefined());

    fireEvent.change(field, { target: { value: "15" } });
    resolveSave(settings);

    expect(await screen.findByText("1 unsaved change")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save settings" })).toBeEnabled();
  });

  it("shows why the service secret is not sent", async () => {
    const user = userEvent.setup();
    secretNote = "The service secret is not sent because the URL differs.";
    renderSettings();

    await user.click(await screen.findByRole("button", { name: /sidecar settings/i }));
    expect(await screen.findAllByText(/service secret is not sent/)).toHaveLength(2);
  });

  it("loads sidecar defaults when an offline sidecar becomes available", async () => {
    const user = userEvent.setup();
    const client = renderSettings();

    await user.click(await screen.findByRole("button", { name: /sidecar settings/i }));
    expect(await screen.findAllByText(/Sidecar is offline/)).toHaveLength(2);

    sidecarOnline = true;
    await client.invalidateQueries({ queryKey: ["sidecar-settings"] });

    await waitFor(() =>
      expect(screen.getByLabelText("Page navigation timeout (ms)")).toHaveValue(12000)
    );
  });

  it("keeps sidecar edits made while a save is in flight", async () => {
    const user = userEvent.setup();
    sidecarOnline = true;
    let resolveSave!: (value: { render: ReturnType<typeof sidecarState>; tts_wrapper: ReturnType<typeof sidecarState> }) => void;
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings/sidecars" && options?.method === "PUT") {
        return new Promise((resolve) => { resolveSave = resolve; });
      }
      if (path === "/api/v1/settings/sidecars") {
        const state = sidecarState(sidecarOnline);
        return Promise.resolve({ render: state, tts_wrapper: state });
      }
      if (path === "/api/v1/settings") return Promise.resolve(settings);
      if (path === "/api/v1/system/status") return Promise.resolve(systemStatus);
      if (path === "/api/v1/prompt") return Promise.resolve({ prompt: "" });
      if (path === "/api/v1/corrections") return Promise.resolve({});
      if (path === "/api/v1/source-fallbacks") return Promise.resolve({ default_proxy: "", min_chars: 0, rules: [], available_proxies: [], builtin: [] });
      if (path === "/api/v1/settings/ocr/languages") return Promise.resolve({ languages: ["en"], default: "en" });
      if (path === "/api/v1/tts/models") return Promise.resolve({ active: null, models: [] });
      if (path.startsWith("/api/v1/jobs")) return Promise.resolve([]);
      if (path === "/api/v1/feeds") return Promise.resolve([]);
      if (path === "/api/v1/feed-rules") return Promise.resolve({ rules: [] });
      return Promise.resolve({});
    });
    renderSettings();

    await user.click(await screen.findByRole("button", { name: /sidecar settings/i }));
    const field = await screen.findByLabelText("Page navigation timeout (ms)");
    fireEvent.change(field, { target: { value: "13000" } });
    await user.click(screen.getByRole("button", { name: "Save sidecar settings" }));
    await waitFor(() => expect(resolveSave).toBeDefined());

    fireEvent.change(field, { target: { value: "14000" } });
    await waitFor(() => expect(field).toHaveValue(14000));
    await act(async () => resolveSave({ render: sidecarState(true), tts_wrapper: sidecarState(true) }));

    await waitFor(() => expect(screen.getByLabelText("Page navigation timeout (ms)")).toHaveValue(14000));
    expect(screen.getByRole("button", { name: "Save sidecar settings" })).toBeEnabled();
  });

  it("saves and resets chapter density controls in the existing settings form", async () => {
    const user = userEvent.setup();
    const chapterDefaults = {
      CHAPTERS_TARGET_SECONDS: 120,
      CHAPTERS_WINDOW_SECONDS: 2700,
      CHAPTERS_MAX_BOUNDARIES: 40,
      CHAPTERS_MIN_CHAPTER_SECONDS: 60,
    };
    const chapterSettings = {
      ...settings,
      allowlist: Object.keys(chapterDefaults),
      defaults: chapterDefaults,
      values: {} as Record<string, number>,
    };
    const implementation = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings") {
        if (options?.method === "PUT") {
          for (const [key, value] of Object.entries(JSON.parse(String(options.body)))) {
            if (value === null) delete chapterSettings.values[key];
            else chapterSettings.values[key] = value as number;
          }
        }
        return Promise.resolve({ ...chapterSettings, values: { ...chapterSettings.values } });
      }
      return implementation(path, options);
    });
    renderSettings(createClient(), "publishing");
    const sectionButton = await screen.findByRole("button", { name: /^Chapters/ });
    await user.click(sectionButton);
    const target = await screen.findByLabelText("Target chapter length (seconds)");
    expect(target).toHaveValue("120");
    expect(screen.getByLabelText("Analysis window (seconds)")).toHaveValue("2700");
    expect(screen.getByLabelText("Maximum topic changes")).toHaveValue("40");
    expect(screen.getByLabelText("Minimum chapter length (seconds)")).toHaveValue("60");
    fireEvent.change(target, { target: { value: "300" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/settings", {
      method: "PUT", body: JSON.stringify({ CHAPTERS_TARGET_SECONDS: 300 }),
    }));
    await waitFor(() => expect(target).toHaveValue("300"));
    const reset = within(sectionButton.closest("section")!).getByRole("button", { name: /reset to defaults/i });
    await waitFor(() => expect(reset).toBeEnabled());
    await user.click(reset);
    expect(target).toHaveValue("120");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/settings", {
      method: "PUT", body: JSON.stringify({ CHAPTERS_TARGET_SECONDS: null }),
    }));
  });

  it("saves the audiobook bitrate under Audio output and finds it by search", async () => {
    const user = userEvent.setup();
    const bitrate = { ...settings, allowlist: ["M4B_BITRATE_KBPS"], defaults: { M4B_BITRATE_KBPS: 64 }, values: {} };
    const implementation = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) =>
      path === "/api/v1/settings" && !options?.method ? Promise.resolve(bitrate) : implementation(path, options)
    );
    renderSettings(createClient(), "voice");
    await user.click(await screen.findByRole("button", { name: /^Audio output/ }));
    expect(screen.getByText(/marks existing audiobooks out of date/)).toBeInTheDocument();
    const field = await screen.findByLabelText("Audiobook bitrate (kbps, 16 to 320)");
    expect(field).toHaveValue("64");
    fireEvent.change(field, { target: { value: "96" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/settings", {
      method: "PUT", body: JSON.stringify({ M4B_BITRATE_KBPS: 96 }),
    }));
  });

  it("renders and saves the TTS API extra body, showing a server rejection", async () => {
    const user = userEvent.setup();
    const ttsSettings = {
      ...settings,
      allowlist: ["TTS_BACKEND", "TTS_API_EXTRA_BODY"],
      values: { TTS_BACKEND: "openai-api" } as Record<string, string>,
      defaults: { TTS_BACKEND: "wrapper", TTS_API_EXTRA_BODY: "" },
    };
    let reject = true;
    const implementation = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/settings") {
        if (options?.method === "PUT") {
          if (reject) {
            reject = false;
            return Promise.reject(Object.assign(new ApiError(400, {}), { detail: { error: "TTS_API_EXTRA_BODY must be a JSON object" } }));
          }
          Object.assign(ttsSettings.values, JSON.parse(String(options.body)));
        }
        return Promise.resolve({ ...ttsSettings, values: { ...ttsSettings.values } });
      }
      return implementation(path, options);
    });
    renderSettings(createClient(), "voice");
    await user.click(await screen.findByRole("button", { name: /^TTS backend/ }));
    const field = await screen.findByLabelText("TTS API extra body");
    fireEvent.change(field, { target: { value: '{"speed": 1.1}' } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("must be a JSON object");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/settings", {
      method: "PUT", body: JSON.stringify({ TTS_API_EXTRA_BODY: '{"speed": 1.1}' }),
    }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument());
    expect(field).toHaveValue('{"speed": 1.1}');
  });
});

describe("SettingsRoute publishing", () => {
  it("offers Feeds and Feed rules, and no longer the single-feed form or key widget", async () => {
    renderSettings(createClient(), "publishing");
    expect(await screen.findByRole("button", { name: /^Feeds/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Feed rules/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Authenticated feeds/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Feed title")).not.toBeInTheDocument();
  });

  it("finds Feeds by a per-feed action in search", async () => {
    const user = userEvent.setup();
    renderSettings(createClient(), "publishing");
    await user.type(await screen.findByLabelText("Search settings"), "recreate");
    expect(await screen.findByText(/1 matching section/)).toBeInTheDocument();
  });
});

describe("SettingsRoute secret encryption", () => {
  const apiError = (status: number, error: string) =>
    Object.assign(new ApiError(status, { error }), { status, detail: { error }, reason: error, message: error });

  function renderSystem() {
    const base = apiMock.getMockImplementation()!;
    return (encryption: unknown, rules: unknown[] = []) => {
      apiMock.mockImplementation((path: string, options?: RequestInit) => {
        if (path === "/api/v1/auth/status") return Promise.resolve({ password_set: true, authenticated: true });
        if (path === "/api/v1/settings" && !options?.method) return Promise.resolve({ ...settings, encryption });
        if (path === "/api/v1/source-fallbacks" && !options?.method) {
          return Promise.resolve({ default_proxy: "", min_chars: 0, rules, available_proxies: [{ key: "render", label: "Render" }], builtin: [] });
        }
        return base(path, options);
      });
    };
  }

  const healthy = { crypto_ready: true, key_source: "env", plaintext_secrets: 0, unreadable_secrets: 0, key_acknowledged: false };

  const LocationProbe = () => <output data-testid="location">{useLocation().search}</output>;

  function renderWithAuth(category: string, extra = "") {
    render(
      <QueryClientProvider client={createClient()}>
        <AuthProvider>
          <MemoryRouter initialEntries={[`/settings?category=${category}${extra}`]}>
            <SettingsRoute />
            <LocationProbe />
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    );
  }

  it("shows the encryption notice at the top of the page, with the API's counts and no section opened", async () => {
    renderSystem()({ ...healthy, plaintext_secrets: 4, unreadable_secrets: 1 });
    renderWithAuth("system");
    expect(await screen.findByText(/4 stored secrets are still plain text/)).toBeInTheDocument();
    expect(screen.getByText(/1 stored secret cannot be read/)).toBeInTheDocument();
    expect(screen.getByText(/4 stored secrets are still plain text/).closest("section")).toBeNull();
  });

  it("shows no encryption notice when everything is encrypted and readable", async () => {
    renderSystem()(healthy);
    renderWithAuth("system");
    await userEvent.setup().click(await screen.findByRole("button", { name: /^Admin access/ }));
    await screen.findByLabelText(/current password/i);
    expect(screen.queryByText(/plain text|cannot be read|cannot be stored/)).not.toBeInTheDocument();
  });

  describe("encryption key reveal", () => {
    const SECRET = "k3y-c2V0dGluZ3MtdGVzdC1rZXktdmFsdWUtMDEyMzQ1Njc4OWFi";
    const crypto = { ...healthy, key_source: "generated" };

    function withKey(over: Record<string, unknown>, passwordSet = true, isMacApp = false) {
      renderSystem()({ ...crypto, ...over });
      const base = apiMock.getMockImplementation()!;
      apiMock.mockImplementation((path: string, options?: RequestInit) => {
        if (path === "/api/v1/auth/status") return Promise.resolve({ password_set: passwordSet, authenticated: true, is_mac_app: isMacApp, setup_token_required: !passwordSet });
        if (path === "/api/v1/setup/encryption-key") return Promise.resolve({ key: SECRET });
        return base(path, options);
      });
    }

    async function openAdminAccess() {
      renderWithAuth("system");
      await userEvent.setup().click(await screen.findByRole("button", { name: /^Admin access/ }));
    }

    it("shows the reminder and reveals and hides the key, which also copies", async () => {
      withKey({});
      await openAdminAccess();
      expect(await screen.findByText(/You have not confirmed that you saved this key/)).toBeInTheDocument();
      expect(screen.getByText(".encryption_key")).toBeInTheDocument();
      expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
      const user = userEvent.setup();
      const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
      await user.click(screen.getByRole("button", { name: "Show encryption key" }));
      expect(await screen.findByText(SECRET)).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Copy key" }));
      expect(writeText).toHaveBeenCalledWith(SECRET);
      await user.click(screen.getByRole("button", { name: "Hide encryption key" }));
      expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
      expect(document.body.textContent).not.toContain(SECRET);
      expect(screen.queryByText(/plain text|cannot be read|cannot be stored/)).not.toBeInTheDocument();
    });

    async function showKey() {
      withKey({});
      await openAdminAccess();
      const user = userEvent.setup();
      await user.click(await screen.findByRole("button", { name: "Show encryption key" }));
      await screen.findByText(SECRET);
      return user;
    }

    it("requests the key once per Show", async () => {
      await showKey();
      expect(apiMock.mock.calls.filter((c) => c[0] === "/api/v1/setup/encryption-key")).toHaveLength(1);
    });

    it("moves focus to the key after Show and back to Show after Hide", async () => {
      const user = await showKey();
      expect(screen.getByRole("textbox", { name: "Encryption key" })).toHaveFocus();
      await user.click(screen.getByRole("button", { name: "Hide encryption key" }));
      expect(screen.getByRole("button", { name: "Show encryption key" })).toHaveFocus();
    });

    it("does not take focus when the key is cleared by collapsing the section", async () => {
      const user = await showKey();
      await user.click(screen.getByRole("button", { name: /^Admin access/ }));
      expect(screen.getByRole("button", { name: /^Admin access/ })).toHaveFocus();
      expect(screen.queryByRole("button", { name: "Show encryption key" })).not.toBeInTheDocument();
    });

    it("clears a shown key when the Admin access section is collapsed", async () => {
      const user = await showKey();
      await user.click(screen.getByRole("button", { name: /^Admin access/ }));
      expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
      expect(document.body.textContent).not.toContain(SECRET);
    });

    it("clears a shown key when another Settings category is chosen", async () => {
      const user = await showKey();
      await user.click(within(screen.getByRole("navigation", { name: "Settings categories" })).getAllByRole("button")[0]);
      expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
      expect(document.body.textContent).not.toContain(SECRET);
    });

    it("clears a shown key when the tab becomes hidden", async () => {
      await showKey();
      const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      visibility.mockRestore();
      await waitFor(() => expect(screen.queryByText(SECRET)).not.toBeInTheDocument());
      expect(document.body.textContent).not.toContain(SECRET);
    });

    it("reminds at the top of the page and its link opens the collapsed Admin access section", async () => {
      withKey({});
      renderWithAuth("system");
      const user = userEvent.setup();
      expect(await screen.findByText("You have not confirmed that you saved the encryption key.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /^Admin access/ })).toHaveAttribute("aria-expanded", "false");
      await user.click(screen.getByRole("link", { name: "Open Admin access" }));
      await waitFor(() => expect(screen.getByRole("button", { name: /^Admin access/ })).toHaveAttribute("aria-expanded", "true"));
    });

    it("opens the section on every click of the reminder link and drops the section from the URL", async () => {
      withKey({});
      renderWithAuth("system");
      const user = userEvent.setup();
      const toggle = () => screen.getByRole("button", { name: /^Admin access/ });
      const link = await screen.findByRole("link", { name: "Open Admin access" });
      await user.click(link);
      await waitFor(() => expect(toggle()).toHaveAttribute("aria-expanded", "true"));
      await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("?category=system"));
      expect(screen.getByTestId("location")).not.toHaveTextContent("section=");
      await user.click(toggle());
      expect(toggle()).toHaveAttribute("aria-expanded", "false");
      await user.click(screen.getByRole("link", { name: "Open Admin access" }));
      await waitFor(() => expect(toggle()).toHaveAttribute("aria-expanded", "true"));
      expect(localStorage.getItem("settings-section-admin-access")).toBe("true");
      await user.click(toggle());
      expect(toggle()).toHaveAttribute("aria-expanded", "false");
      expect(localStorage.getItem("settings-section-admin-access")).toBe("false");
    });

    it("scrolls the opened section header into view and focuses it", async () => {
      withKey({});
      renderWithAuth("system");
      const link = await screen.findByRole("link", { name: "Open Admin access" });
      await userEvent.setup().click(link);
      const toggle = screen.getByRole("button", { name: /^Admin access/ });
      await waitFor(() => expect(toggle).toHaveFocus());
      expect(scrollIntoView).toHaveBeenCalledWith({ block: "start", behavior: "smooth" });
      expect(scrollIntoView.mock.contexts).toContain(toggle);
    });

    it("scrolls without animation when the user prefers reduced motion", async () => {
      vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce"), media: query }));
      withKey({});
      renderWithAuth("system");
      await userEvent.setup().click(await screen.findByRole("link", { name: "Open Admin access" }));
      await waitFor(() => expect(scrollIntoView).toHaveBeenCalledWith({ block: "start", behavior: "auto" }));
      vi.unstubAllGlobals();
    });

    it("selects the category of a deep-linked section outside the active one, opens it and drops the param", async () => {
      withKey({});
      renderWithAuth("services", "&section=admin-access");
      const toggle = await screen.findByRole("button", { name: /^Admin access/ });
      await waitFor(() => expect(toggle).toHaveAttribute("aria-expanded", "true"));
      expect(toggle).toHaveFocus();
      expect(screen.getByRole("heading", { name: "System", level: 2 }).closest("section")).not.toHaveAttribute("hidden");
      await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent("?category=system"));
      expect(screen.getByTestId("location")).not.toHaveTextContent("section=");
    });

    it("leaves the page as is and drops the param once for a section that does not exist", async () => {
      withKey({});
      renderWithAuth("system", "&section=nope");
      await screen.findByRole("button", { name: /^Admin access/ });
      await waitFor(() => expect(screen.getByTestId("location")).not.toHaveTextContent("section="));
      expect(screen.getByTestId("location")).toHaveTextContent("?category=system");
      expect(screen.getByRole("button", { name: /^Admin access/ })).toHaveAttribute("aria-expanded", "false");
    });

    it("gives every rendered section its own storage key", async () => {
      withKey({});
      renderWithAuth("system");
      await screen.findByRole("button", { name: /^Admin access/ });
      const sections = document.querySelectorAll("section.section");
      const keys = Object.keys(localStorage).filter((k) => k.startsWith("settings-section-"));
      expect(sections.length).toBeGreaterThan(5);
      expect(keys).toHaveLength(sections.length);
    });

    it("starts Admin access from the key it shared with Security, until it has its own", async () => {
      localStorage.setItem("settings-section-security", "true");
      withKey({});
      renderWithAuth("system");
      const toggle = await screen.findByRole("button", { name: /^Admin access/ });
      expect(toggle).toHaveAttribute("aria-expanded", "true");
      await userEvent.setup().click(toggle);
      expect(localStorage.getItem("settings-section-admin-access")).toBe("false");
      expect(localStorage.getItem("settings-section-security")).toBe("true");
    });

    it("has no top-of-page reminder before a password is set", async () => {
      withKey({}, false);
      renderWithAuth("system");
      await screen.findByRole("button", { name: /^Admin access/ });
      await waitFor(() => expect(apiMock.mock.calls.some((c) => c[0] === "/api/v1/settings")).toBe(true));
      expect(screen.queryByText("You have not confirmed that you saved the encryption key.")).not.toBeInTheDocument();
    });

    it("has no top-of-page reminder once the key is confirmed or when it comes from the environment", async () => {
      withKey({ key_acknowledged: true });
      renderWithAuth("system");
      await screen.findByRole("button", { name: /^Admin access/ });
      await waitFor(() => expect(apiMock.mock.calls.some((c) => c[0] === "/api/v1/settings")).toBe(true));
      expect(screen.queryByText("You have not confirmed that you saved the encryption key.")).not.toBeInTheDocument();
      cleanup();
      withKey({ key_source: "env" });
      renderWithAuth("system");
      await screen.findByRole("button", { name: /^Admin access/ });
      expect(screen.queryByText("You have not confirmed that you saved the encryption key.")).not.toBeInTheDocument();
    });

    describe("confirming the key", () => {
      function stateAfterAck() {
        let acknowledged = false;
        const base = apiMock.getMockImplementation()!;
        apiMock.mockImplementation((path: string, options?: RequestInit) => {
          if (path === "/api/v1/setup/encryption-key/acknowledge") {
            acknowledged = true;
            return Promise.resolve({ key_acknowledged: true });
          }
          if (path === "/api/v1/settings" && !options?.method) {
            return Promise.resolve({ ...settings, encryption: { ...crypto, key_acknowledged: acknowledged } });
          }
          return base(path, options);
        });
      }

      it("offers the tick only while the key is shown and not yet confirmed, and ticking removes the reminder", async () => {
        withKey({});
        stateAfterAck();
        await openAdminAccess();
        const user = userEvent.setup();
        await screen.findByText(/You have not confirmed that you saved this key/);
        expect(screen.queryByRole("checkbox", { name: "I saved this key" })).not.toBeInTheDocument();
        await user.click(await screen.findByRole("button", { name: "Show encryption key" }));
        await user.click(await screen.findByRole("checkbox", { name: "I saved this key" }));
        await waitFor(() =>
          expect(apiMock.mock.calls.filter((c) => c[0] === "/api/v1/setup/encryption-key/acknowledge")).toHaveLength(1)
        );
        expect(apiMock.mock.calls.find((c) => c[0] === "/api/v1/setup/encryption-key/acknowledge")![1]).toMatchObject({ method: "POST" });
        await waitFor(() => expect(screen.queryByText(/You have not confirmed that you saved this key/)).not.toBeInTheDocument());
        expect(screen.queryByText("You have not confirmed that you saved the encryption key.")).not.toBeInTheDocument();
        expect(screen.queryByRole("checkbox", { name: "I saved this key" })).not.toBeInTheDocument();
      });

      it("confirms with a status in place of the tick and keeps the key shown", async () => {
        withKey({});
        stateAfterAck();
        await openAdminAccess();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Show encryption key" }));
        await user.click(await screen.findByRole("checkbox", { name: "I saved this key" }));
        expect(await screen.findByText("Key confirmed.")).toHaveAttribute("role", "status");
        expect(screen.queryByRole("checkbox", { name: "I saved this key" })).not.toBeInTheDocument();
        expect(screen.getByText(SECRET)).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Hide encryption key" }));
        await user.click(screen.getByRole("button", { name: "Show encryption key" }));
        expect(await screen.findByText("Key confirmed.")).toBeInTheDocument();
      });

      it("moves focus to Hide encryption key when the keyboard confirms the key", async () => {
        withKey({});
        stateAfterAck();
        await openAdminAccess();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Show encryption key" }));
        const tick = await screen.findByRole("checkbox", { name: "I saved this key" });
        tick.focus();
        await user.keyboard(" ");
        await screen.findByText("Key confirmed.");
        expect(screen.getByRole("button", { name: "Hide encryption key" })).toHaveFocus();
      });

      it("shows no tick once the key is confirmed", async () => {
        withKey({ key_acknowledged: true });
        await openAdminAccess();
        await userEvent.setup().click(await screen.findByRole("button", { name: "Show encryption key" }));
        await screen.findByText(SECRET);
        expect(screen.queryByRole("checkbox", { name: "I saved this key" })).not.toBeInTheDocument();
      });

      it("shows the error when the confirmation fails", async () => {
        withKey({});
        const base = apiMock.getMockImplementation()!;
        apiMock.mockImplementation((path: string, options?: RequestInit) =>
          path === "/api/v1/setup/encryption-key/acknowledge" ? Promise.reject(new Error("boom")) : base(path, options)
        );
        await openAdminAccess();
        const user = userEvent.setup();
        await user.click(await screen.findByRole("button", { name: "Show encryption key" }));
        await user.click(await screen.findByRole("checkbox", { name: "I saved this key" }));
        expect(await screen.findByText("Could not save your confirmation. Try again.")).toBeInTheDocument();
        expect(screen.getByRole("checkbox", { name: "I saved this key" })).not.toBeChecked();
      });
    });

    it("drops the reminder once the key is acknowledged but still offers the key", async () => {
      withKey({ key_acknowledged: true });
      await openAdminAccess();
      expect(await screen.findByRole("button", { name: "Show encryption key" })).toBeInTheDocument();
      expect(screen.queryByText(/You have not confirmed/)).not.toBeInTheDocument();
    });

    it("uses the Mac wording in the Mac app", async () => {
      withKey({}, true, true);
      await openAdminAccess();
      await screen.findByRole("button", { name: "Show encryption key" });
      expect(screen.queryByText(".encryption_key")).not.toBeInTheDocument();
    });

    it("is absent for an environment passphrase", async () => {
      withKey({ key_source: "env" });
      await openAdminAccess();
      await screen.findByLabelText(/current password/i);
      expect(screen.queryByRole("button", { name: "Show encryption key" })).not.toBeInTheDocument();
    });

    it("accepts a setup token for the first password and hides the encryption key", async () => {
      withKey({}, false);
      await openAdminAccess();
      const user = userEvent.setup();
      await user.type(await screen.findByLabelText(/^Password \(minimum/), "longpassword");
      await user.type(screen.getByLabelText("Confirm password"), "longpassword");
      await user.type(screen.getByLabelText("Setup token"), "tok123{Enter}");
      await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/auth/password", expect.objectContaining({
        method: "PUT",
        headers: { "X-Audicle-Setup-Token": "tok123" },
      })));
      expect(screen.queryByRole("button", { name: "Show encryption key" })).not.toBeInTheDocument();
    });

    it("keeps Save disabled until the confirm field matches, and says when it does not", async () => {
      withKey({}, false);
      await openAdminAccess();
      const user = userEvent.setup();
      await user.type(await screen.findByLabelText(/^Password \(minimum/), "longpassword");
      await user.type(screen.getByLabelText("Setup token"), "tok123");
      const confirm = screen.getByLabelText("Confirm password");
      expect(confirm).toHaveAttribute("autocomplete", "new-password");
      await user.type(confirm, "longpass");
      expect(screen.getByText("Passwords do not match.")).toBeInTheDocument();
      expect(confirm).toHaveAttribute("aria-invalid", "true");
      expect(confirm).toHaveAttribute("aria-describedby", screen.getByText("Passwords do not match.").id);
      expect(screen.getByRole("button", { name: "Set password" })).toBeDisabled();
      await user.type(confirm, "word");
      expect(screen.queryByText("Passwords do not match.")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Set password" })).toBeEnabled();
    });

    it("reads the key facts from the settings and never fetches the setup state", async () => {
      withKey({});
      await openAdminAccess();
      await screen.findByRole("button", { name: "Show encryption key" });
      expect(apiMock.mock.calls.some((c) => c[0] === "/api/v1/setup/state")).toBe(false);
    });

    it("shows the server's refusal", async () => {
      withKey({});
      const base = apiMock.getMockImplementation()!;
      apiMock.mockImplementation((path: string, options?: RequestInit) =>
        path === "/api/v1/setup/encryption-key" ? Promise.reject(apiError(401, "login required")) : base(path, options)
      );
      await openAdminAccess();
      await userEvent.setup().click(await screen.findByRole("button", { name: "Show encryption key" }));
      expect(await screen.findByText("login required")).toBeInTheDocument();
    });
  });

  it("shows the server's message when saving an API key is refused", async () => {
    const user = userEvent.setup();
    const message = "Secret encryption must be set up before API keys can be saved. Set AUDICLE_MASTER_PASSPHRASE and restart.";
    const set = renderSystem();
    set(healthy);
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) =>
      path === "/api/v1/settings" && options?.method === "PUT" ? Promise.reject(apiError(409, message)) : base(path, options)
    );
    renderWithAuth("services");
    fireEvent.change(await screen.findByLabelText("LLM timeout (seconds)"), { target: { value: "75" } });
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it("notes an unreadable cookie jar and shows the server's message when a jar save is refused", async () => {
    const user = userEvent.setup();
    const message = "Secret encryption must be set up before cookie jars can be saved. Set AUDICLE_MASTER_PASSPHRASE and restart.";
    const set = renderSystem();
    set(healthy, [
      { id: "aa11", host: "wsj.com", proxy: "render", custom_template: "", cookies: "********", cookies_unreadable: true },
      { id: "bb22", host: "ft.com", proxy: "render", custom_template: "", cookies: "********", cookies_unreadable: false },
    ]);
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) =>
      path === "/api/v1/source-fallbacks" && options?.method === "PUT" ? Promise.reject(apiError(409, message)) : base(path, options)
    );
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    const notes = await screen.findAllByText(/cannot be read with the current key\. Restoring the previous passphrase or key file makes them readable again\. Entering new cookies replaces them/);
    expect(notes).toHaveLength(1);
    expect(screen.queryByText(/deletes them/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    expect(await screen.findByText(`Save failed: ${message}`)).toBeInTheDocument();
    const jars = screen.getAllByPlaceholderText("name=value; name2=value2");
    fireEvent.change(jars[0], { target: { value: "" } });
    expect(screen.queryByText(/cannot be read with the current key/)).not.toBeInTheDocument();
  });

  const savedRules = [
    { id: "aa11", host: "x.com", proxy: "render", custom_template: "", cookies: "********", cookies_unreadable: false },
    { id: "bb22", host: "x.com", proxy: "render", custom_template: "", cookies: "********", cookies_unreadable: false },
  ];

  function captureRulePuts(response: (body: { rules: unknown[] }) => unknown) {
    const bodies: { rules: Record<string, unknown>[] }[] = [];
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: RequestInit) => {
      if (path === "/api/v1/source-fallbacks" && options?.method === "PUT") {
        const body = JSON.parse(options.body as string);
        bodies.push(body);
        return response(body) as Promise<unknown>;
      }
      return base(path, options);
    });
    return bodies;
  }

  it("sends each saved rule's id, keeps it through a removal, and sends none for a new rule", async () => {
    const user = userEvent.setup();
    renderSystem()(healthy, savedRules);
    const bodies = captureRulePuts((body) =>
      Promise.resolve({ default_proxy: "", min_chars: 0, rules: body.rules.map((r, i) => ({ ...(r as object), id: (r as { id?: string }).id ?? `new${i}`, cookies: "********", cookies_unreadable: false })), available_proxies: [], builtin: [] })
    );
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    await user.click((await screen.findAllByRole("button", { name: "Remove override for x.com" }))[0]);
    await user.click(screen.getByRole("button", { name: "Add site" }));
    await user.type(screen.getAllByLabelText("Site domain")[1], "new.com");
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].rules.map((r) => [r.id, r.host, r.cookies])).toEqual([
      ["bb22", "x.com", "********"],
      [undefined, "new.com", ""],
    ]);
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1].rules.map((r) => r.id)).toEqual(["bb22", "new1"]);
  });

  it("marks a stored rule the server flags invalid, with the reason", async () => {
    renderSystem()(healthy, [
      { id: "bb22", host: "bad host", proxy: "render", custom_template: "", cookies: "", cookies_unreadable: false, invalid: true, invalid_reason: "host must be a bare domain" },
      savedRules[0],
    ]);
    renderWithAuth("extraction");
    await userEvent.setup().click(await screen.findByRole("button", { name: /^Site overrides/ }));
    expect(await screen.findAllByText(/is invalid and is skipped: host must be a bare domain/)).toHaveLength(1);
  });

  it("clears the invalid marker once the fixed rule saves", async () => {
    const user = userEvent.setup();
    renderSystem()(healthy, [
      { id: "bb22", host: "bad host", proxy: "", custom_template: "", cookies: "", cookies_unreadable: false, invalid: true, invalid_reason: "host must be a bare domain" },
    ]);
    captureRulePuts((body) =>
      Promise.resolve({ default_proxy: "", min_chars: 0, rules: body.rules.map((r) => ({ ...(r as object), cookies_unreadable: false, invalid: false, invalid_reason: "" })), available_proxies: [], builtin: [] })
    );
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    const host = await screen.findByLabelText("Site domain");
    await user.clear(host);
    await user.type(host, "good.com");
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    await screen.findByText("Saved");
    expect(screen.queryByText(/is invalid and is skipped/)).not.toBeInTheDocument();
  });

  const leavePrevented = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  it("keeps the unsaved state for a threshold edited while the save is in flight", async () => {
    const user = userEvent.setup();
    renderSystem()(healthy, savedRules.slice(0, 1));
    let finish!: (value: unknown) => void;
    captureRulePuts((body) => new Promise((resolve) => { finish = () => resolve({ default_proxy: "", min_chars: 0, rules: body.rules, available_proxies: [], builtin: [] }); }));
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    expect(leavePrevented()).toBe(false);
    await user.click(await screen.findByRole("button", { name: "Save site overrides" }));
    await waitFor(() => expect(finish).toBeDefined());
    fireEvent.change(screen.getByLabelText("Teaser threshold (characters)"), { target: { value: "4321" } });
    finish(undefined);
    await screen.findByRole("button", { name: "Save site overrides" });
    expect(leavePrevented()).toBe(true);
  });

  it("drops the mask and the unreadable note of a jar the server deleted because the strategy no longer takes cookies", async () => {
    const user = userEvent.setup();
    renderSystem()(healthy, [
      { id: "aa11", host: "x.com", proxy: "render", custom_template: "", cookies: "********", cookies_unreadable: true },
    ]);
    captureRulePuts((body) =>
      Promise.resolve({ default_proxy: "", min_chars: 0, rules: body.rules.map((r) => ({ ...(r as object), cookies: "", cookies_unreadable: false })), available_proxies: [], builtin: [] })
    );
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    await user.selectOptions(await screen.findByLabelText("Extraction strategy for x.com"), "");
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    await screen.findByRole("button", { name: "Save site overrides" });
    await user.selectOptions(screen.getByLabelText("Extraction strategy for x.com"), "render");
    expect(screen.getByPlaceholderText("name=value; name2=value2")).toHaveValue("");
    expect(screen.queryByText(/cannot be read with the current key/)).not.toBeInTheDocument();
  });

  it("shows the server's refusal when the host of a saved jar is edited and the jar is left as is", async () => {
    const user = userEvent.setup();
    const message = "the host changed from x.com to y.com: enter the cookies again, or send an empty value to clear them";
    renderSystem()(healthy, savedRules.slice(0, 1));
    captureRulePuts(() => Promise.reject(apiError(400, message)));
    renderWithAuth("extraction");
    await user.click(await screen.findByRole("button", { name: /^Site overrides/ }));
    fireEvent.change(await screen.findByLabelText("Site domain"), { target: { value: "y.com" } });
    await user.click(screen.getByRole("button", { name: "Save site overrides" }));
    expect(await screen.findByText(`Save failed: ${message}`)).toBeInTheDocument();
  });
});

describe("SettingsRoute system status", () => {
  it("renders the section above the search, in every category", async () => {
    for (const category of ["services", "security"]) {
      const { unmount } = render(
        <QueryClientProvider client={createClient()}>
          <MemoryRouter initialEntries={[`/settings?category=${category}`]}>
            <SettingsRoute />
          </MemoryRouter>
        </QueryClientProvider>
      );
      const heading = await screen.findByText("System status");
      const search = screen.getByRole("searchbox", { name: "Search settings" });
      expect(heading.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(await screen.findByText("9.9.9")).toBeInTheDocument();
      unmount();
    }
  });

  it("stays visible while a search is running", async () => {
    const user = userEvent.setup();
    renderSettings();
    await screen.findByText("9.9.9");
    await user.type(screen.getByRole("searchbox", { name: "Search settings" }), "timeout");
    expect(screen.getByText("9.9.9")).toBeVisible();
  });
});
