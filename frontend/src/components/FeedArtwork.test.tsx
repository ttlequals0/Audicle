import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedArtwork from "./FeedArtwork";
import { feedRow } from "../test/feedFixtures";

const { apiMock, postFormMock } = vi.hoisted(() => ({ apiMock: vi.fn(), postFormMock: vi.fn() }));

vi.mock("../lib/api", async () => ({
  ...(await vi.importActual<typeof import("../lib/api")>("../lib/api")),
  api: apiMock,
  postForm: postFormMock,
}));

afterEach(() => {
  cleanup();
  apiMock.mockReset();
  postFormMock.mockReset();
});

function renderArtwork() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(
    <QueryClientProvider client={client}>
      <FeedArtwork feed={feedRow("f2", "Tech Reads", { artwork_uploaded: true, artwork_source: "upload" })} />
    </QueryClientProvider>
  );
  return () => invalidate.mock.calls.map(([filter]) => filter?.queryKey);
}

describe("FeedArtwork", () => {
  it("refreshes only the feed and episode lists after an upload", async () => {
    const user = userEvent.setup();
    postFormMock.mockResolvedValue({});
    const keys = renderArtwork();
    await user.upload(
      screen.getByLabelText("Upload image"),
      new File(["x"], "cover.png", { type: "image/png" })
    );
    await waitFor(() => expect(keys()).toEqual([["feeds"], ["episodes"]]));
  });

  it("refreshes only the feed and episode lists after a removal", async () => {
    const user = userEvent.setup();
    apiMock.mockResolvedValue({});
    const keys = renderArtwork();
    await user.click(screen.getByRole("button", { name: "Remove uploaded image" }));
    await waitFor(() => expect(keys()).toEqual([["feeds"], ["episodes"]]));
  });
});
