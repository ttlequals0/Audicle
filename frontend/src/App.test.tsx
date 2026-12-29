import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import App from "./App";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

vi.mock("./lib/api", () => ({ api: apiMock }));
vi.mock("./lib/useHealthLive", () => ({ useHealthLive: () => ({ data: { version: "test" } }) }));
vi.mock("./components/PullToRefresh", () => ({ default: () => null }));
vi.mock("./components/OpenModeBanner", () => ({ default: () => <div data-testid="open-mode-banner" /> }));
vi.mock("./routes/Home", () => ({ default: () => <h1>Home page</h1> }));
vi.mock("./routes/Feed", () => ({ default: () => <h1>Feed page</h1> }));
vi.mock("./routes/Settings", () => ({ default: () => <h1>Settings page</h1> }));
vi.mock("./routes/Setup", () => ({ default: () => <h1>Setup page</h1> }));

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <App />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  apiMock.mockImplementation((path: string) => {
    if (path === "/api/v1/auth/status") return Promise.resolve({ password_set: true, authenticated: true });
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
  vi.restoreAllMocks();
});

describe("App safe-area gutters", () => {
  it("uses safe-x instead of px-4 on the header and main containers", async () => {
    renderApp();
    await screen.findByRole("heading", { name: "Home page" });

    const headerInner = screen.getByRole("banner").firstElementChild as HTMLElement;
    for (const el of [headerInner, screen.getByRole("main")]) {
      expect(el).toHaveClass("safe-x");
      expect(el).not.toHaveClass("px-4");
    }
  });
});

describe("App main focus", () => {
  it("returns to the top before focusing the main landmark after route changes", async () => {
    const user = userEvent.setup();
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    renderApp();

    await screen.findByRole("heading", { name: "Home page" });
    await user.click(screen.getByRole("link", { name: "Settings" }));

    const main = screen.getByRole("main");
    await waitFor(() => expect(main).toHaveFocus());
    expect(scroll).toHaveBeenCalledWith({ top: 0, behavior: "auto" });
  });

  it("keeps the skip-link main focus below the sticky header", async () => {
    const user = userEvent.setup();
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    renderApp();

    await screen.findByRole("heading", { name: "Home page" });
    await user.click(screen.getByRole("link", { name: "Skip to main content" }));

    expect(screen.getByRole("main")).toHaveFocus();
    expect(scroll).toHaveBeenCalledWith({ top: 0, behavior: "auto" });
  });
});

describe("App setup gate", () => {
  const withStatus = (status: Record<string, unknown>) =>
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/auth/status") return Promise.resolve({ authenticated: true, ...status });
      return Promise.resolve({});
    });

  it("sends a fresh install to /setup and hides OpenModeBanner there", async () => {
    withStatus({ password_set: false, setup_complete: false, setup_needed: true });
    renderApp();
    expect(await screen.findByRole("heading", { name: "Setup page" })).toBeInTheDocument();
    expect(screen.queryByTestId("open-mode-banner")).not.toBeInTheDocument();
  });

  it("shows the release banner under the reload banner everywhere but /setup", async () => {
    const release = { version: "9.0.0", release_date: null, url: null, notes: "" };
    const answer = (status: Record<string, unknown>) => (path: string) => {
      if (path === "/api/v1/auth/status") return Promise.resolve({ authenticated: true, ...status });
      if (path === "/api/v1/settings/update-check") return Promise.resolve({ enabled: true, channel: "stable" });
      if (path === "/api/v1/system/updates") {
        return Promise.resolve({ current: { version: "1.0.0" }, stable: release, edge: release, channel: "stable", update_available: true, enabled: true });
      }
      return Promise.resolve({});
    };
    apiMock.mockImplementation(answer({ password_set: true }));
    renderApp();
    expect(await screen.findByText(/Audicle 9\.0\.0 is available/)).toBeInTheDocument();
    cleanup();
    apiMock.mockClear();

    apiMock.mockImplementation(answer({ password_set: false, setup_needed: true }));
    renderApp();
    expect(await screen.findByRole("heading", { name: "Setup page" })).toBeInTheDocument();
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/system/updates");
    expect(screen.queryByText(/is available/)).not.toBeInTheDocument();
  });

  it("leaves an existing open-mode install alone and never fetches the setup state", async () => {
    withStatus({ password_set: false, setup_complete: false, setup_needed: false });
    renderApp();
    expect(await screen.findByRole("heading", { name: "Home page" })).toBeInTheDocument();
    expect(screen.getByTestId("open-mode-banner")).toBeInTheDocument();
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/setup/state");
  });

  it("does not fetch the setup state on Home or Settings of a complete install", async () => {
    const user = userEvent.setup();
    withStatus({ password_set: true, setup_complete: true });
    renderApp();
    await screen.findByRole("heading", { name: "Home page" });
    await user.click(screen.getByRole("link", { name: "Settings" }));
    await screen.findByRole("heading", { name: "Settings page" });
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/setup/state");
  });
});
