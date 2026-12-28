import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import SystemStatusSection from "./SystemStatusSection";
import type { SystemStatus } from "../lib/systemStatus";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("../lib/api", () => ({ api: apiMock }));

const AGO = new Date(Date.now() - 3 * 60_000).toISOString();

function status(patch: Partial<SystemStatus> = {}): SystemStatus {
  return {
    version: "1.2.3",
    uptime_seconds: 90_000,
    llm: {
      configured: true,
      provider: "anthropic",
      model: "claude-test",
      last_call: { at: AGO, outcome: "success", provider: "anthropic", model: "claude-test", error_class: null },
    },
    tts: {
      backend: "wrapper",
      configured: true,
      available: true,
      probed: true,
      detail: null,
      model_loaded: true,
      reference_loaded: true,
      device: "cuda",
      checked_at: AGO,
      last_job: { at: AGO, outcome: "success", error_class: null },
    },
    culvert: { enabled: false, status: null },
    ...patch,
  };
}

function renderSection() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SystemStatusSection />
    </QueryClientProvider>
  );
}

async function openPanel(data: SystemStatus) {
  apiMock.mockResolvedValue(data);
  renderSection();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /System health/ }));
  return user;
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("SystemStatusSection", () => {
  it("shows version and uptime, with the health panel collapsed", async () => {
    apiMock.mockResolvedValue(status());
    renderSection();
    expect(await screen.findByText("1.2.3")).toBeInTheDocument();
    expect(screen.getByText("1d 1h 0m")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /System health/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("LLM provider")).not.toBeInTheDocument();
  });

  it("says what is loading", () => {
    apiMock.mockReturnValue(new Promise(() => undefined));
    renderSection();
    expect(screen.getByRole("status")).toHaveTextContent("Loading system status");
  });

  it("offers Retry after an error", async () => {
    apiMock.mockRejectedValueOnce(new Error("boom"));
    renderSection();
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the system status");
    apiMock.mockResolvedValue(status());
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("1.2.3")).toBeInTheDocument();
  });

  it.each([
    ["Healthy", status()],
    [
      "Warning",
      status({
        llm: {
          ...status().llm,
          last_call: { at: AGO, outcome: "failure", provider: "anthropic", model: "m", error_class: "LLMTimeoutError" },
        },
      }),
    ],
    [
      "Warning",
      status({ tts: { ...status().tts, last_job: { at: AGO, outcome: "failure", error_class: "TTSProviderError" } } }),
    ],
    ["Warning", status({ culvert: { enabled: true, status: { state: "offline" } } })],
    ["Healthy", status({ culvert: { enabled: true, status: { state: "reconnecting" } } })],
    ["Critical", status({ tts: { ...status().tts, available: false, detail: "not reachable" } })],
  ])("rolls up to %s", async (pill, data) => {
    await openPanel(data);
    const button = screen.getByRole("button", { name: /System health/ });
    expect(button).toHaveTextContent(pill);
  });

  it("words the LLM row for each state", async () => {
    await openPanel(status());
    expect(screen.getByText(/Anthropic, claude-test, last call succeeded 3 minutes ago/)).toBeInTheDocument();
    cleanup();
    await openPanel(status({ llm: { configured: false, provider: null, model: null, last_call: null } }));
    expect(screen.getByText("not configured")).toBeInTheDocument();
    cleanup();
    await openPanel(status({ llm: { ...status().llm, last_call: null } }));
    expect(screen.getByText(/Anthropic, claude-test, no calls yet/)).toBeInTheDocument();
    cleanup();
    await openPanel(
      status({
        llm: {
          ...status().llm,
          last_call: { at: AGO, outcome: "failure", provider: "anthropic", model: "m", error_class: "LLMTimeoutError" },
        },
      })
    );
    expect(screen.getByText(/last call failed 3 minutes ago \(LLMTimeoutError\)/)).toBeInTheDocument();
  });

  it("words the TTS row for each state", async () => {
    await openPanel(status());
    expect(
      screen.getByText("Built-in voice engine (cuda), available; last job succeeded 3 minutes ago")
    ).toBeInTheDocument();
    cleanup();
    await openPanel(
      status({
        tts: {
          ...status().tts,
          backend: "api",
          device: null,
          available: false,
          detail: "not reachable",
          last_job: { at: AGO, outcome: "failure", error_class: "TTSTimeoutError" },
        },
      })
    );
    expect(
      screen.getByText("Speech API, unavailable; last job failed 3 minutes ago (TTSTimeoutError)")
    ).toBeInTheDocument();
    expect(screen.getByText("not reachable")).toBeInTheDocument();
  });

  it("shows the Culvert row with its state text, and hides it when disabled", async () => {
    await openPanel(status({ culvert: { enabled: true, status: { state: "connected" } } }));
    expect(screen.getByText("Culvert")).toBeInTheDocument();
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText(/The relay is serving your feeds/)).toBeInTheDocument();
    cleanup();
    await openPanel(status());
    expect(screen.queryByText("Culvert")).not.toBeInTheDocument();
  });

  it("Check now asks for a fresh probe and shows the result", async () => {
    const user = await openPanel(status());
    apiMock.mockResolvedValue(status({ tts: { ...status().tts, available: false, detail: "model not loaded" } }));
    await user.click(screen.getByRole("button", { name: "Check now" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/system/status?probe=1"));
    expect(await screen.findByText("model not loaded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /System health/ })).toHaveTextContent("Critical");
  });
});
