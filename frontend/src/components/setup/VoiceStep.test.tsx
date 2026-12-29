import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import VoiceStep from "./VoiceStep";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("../../lib/api", () => ({
  api: apiMock,
  ApiError: class extends Error {},
  readCsrf: () => null,
}));

let client: QueryClient;
const fetchMock = vi.fn();

beforeEach(() => {
  apiMock.mockImplementation((path: string) => {
    if (path === "/api/v1/setup/state") return Promise.resolve({ steps: { voice: false } });
    if (path === "/api/v1/reference/slots")
      return Promise.resolve([{ slot: 1, filled: true, label: null, duration_secs: 4 }]);
    if (path === "/api/v1/settings") return Promise.resolve({ values: {}, defaults: {}, allowlist: [], feed_url: "" });
    return Promise.resolve({});
  });
  fetchMock.mockResolvedValue({ ok: true, status: 200 });
  vi.stubGlobal("fetch", fetchMock);
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <VoiceStep />
    </QueryClientProvider>
  );
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

describe("VoiceStep", () => {
  it("explains the terms and that auditioning is optional", async () => {
    await screen.findByLabelText("Name for reference voice slot 1");
    expect(screen.getByText(/give it a name/)).toBeInTheDocument();
    expect(screen.getByText(/enter a sentence under Audition sample text and select Audition; this is optional/)).toBeInTheDocument();
  });

  it("refreshes the setup state after an upload and after a rename", async () => {
    const user = userEvent.setup();
    const spy = vi.spyOn(client, "invalidateQueries");
    await screen.findByLabelText("Name for reference voice slot 1");
    await user.upload(screen.getByLabelText("Replace"), new File(["x"], "v.wav", { type: "audio/wav" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith({ queryKey: ["setup-state"] }));
    spy.mockClear();
    await user.type(screen.getByLabelText("Name for reference voice slot 1"), "Narrator{Enter}");
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/v1/reference/slots/1/label", expect.objectContaining({ method: "PUT" })));
    await waitFor(() => expect(spy).toHaveBeenCalledWith({ queryKey: ["setup-state"] }));
  });

  it("shows the name hint while a clip has no name", async () => {
    expect(await screen.findByText("Give the voice a name to continue.")).toBeInTheDocument();
  });
});
