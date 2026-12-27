import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FinishSetupLink from "./FinishSetupLink";

const { apiMock, authMock } = vi.hoisted(() => ({ apiMock: vi.fn(), authMock: vi.fn() }));

vi.mock("../../lib/api", () => ({ api: apiMock }));
vi.mock("../../lib/auth", () => ({ useAuth: authMock }));

function renderLink() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <FinishSetupLink />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("FinishSetupLink", () => {
  it("is hidden once setup is complete", () => {
    authMock.mockReturnValue({ status: { setup_complete: true }, refresh: vi.fn() });
    renderLink();
    expect(screen.queryByText("Finish setup")).not.toBeInTheDocument();
  });

  it("marks setup complete on the server when skipped", async () => {
    const refresh = vi.fn();
    authMock.mockReturnValue({ status: { setup_complete: false }, refresh });
    apiMock.mockResolvedValue({});
    renderLink();
    await userEvent.click(screen.getByRole("button", { name: "Skip setup" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/setup/complete", { method: "POST" }));
    await waitFor(() => expect(screen.queryByText("Finish setup")).not.toBeInTheDocument());
    expect(refresh).toHaveBeenCalled();
  });
});
