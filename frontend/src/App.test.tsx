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

const steps = { password: false, ai_provider: false, voice: false, feed: false, feed_access: false };
let setupState: Record<string, unknown> = {
  complete: true,
  password_set: true,
  token_required: false,
  steps: { ...steps, password: true },
  is_mac_app: false,
};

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
    if (path === "/api/v1/setup/state") return Promise.resolve(setupState);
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
  const withSetup = (state: Record<string, unknown>, passwordSet: boolean) => {
    setupState = { token_required: false, is_mac_app: false, ...state };
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/auth/status") return Promise.resolve({ password_set: passwordSet, authenticated: true });
      if (path === "/api/v1/setup/state") return Promise.resolve(setupState);
      return Promise.resolve({});
    });
  };

  it("sends a fresh install to /setup and hides OpenModeBanner there", async () => {
    withSetup({ complete: false, password_set: false, steps }, false);
    renderApp();
    expect(await screen.findByRole("heading", { name: "Setup page" })).toBeInTheDocument();
    expect(screen.queryByTestId("open-mode-banner")).not.toBeInTheDocument();
  });

  it("leaves an existing open-mode install alone", async () => {
    withSetup({ complete: false, password_set: false, steps: { ...steps, ai_provider: true, feed: true } }, false);
    renderApp();
    expect(await screen.findByRole("heading", { name: "Home page" })).toBeInTheDocument();
    expect(screen.getByTestId("open-mode-banner")).toBeInTheDocument();
  });

  it("does not fetch setup state once auth status reports setup complete", async () => {
    apiMock.mockImplementation((path: string) => {
      if (path === "/api/v1/auth/status") {
        return Promise.resolve({ password_set: true, authenticated: true, setup_complete: true });
      }
      return Promise.resolve({});
    });
    renderApp();
    await screen.findByRole("heading", { name: "Home page" });
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/setup/state");
  });

  it("leaves a complete install alone", async () => {
    withSetup({ complete: true, password_set: true, steps: { ...steps, password: true } }, true);
    renderApp();
    expect(await screen.findByRole("heading", { name: "Home page" })).toBeInTheDocument();
  });
});
