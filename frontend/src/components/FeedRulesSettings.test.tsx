import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedRulesWidget from "./FeedRulesSettings";
import { ApiError } from "../lib/api";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

vi.mock("../lib/api", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(status = 500, detail: unknown = "") {
      super(`HTTP ${status}`);
      this.status = status;
      this.detail = detail;
    }
  },
}));

const ref = (id: string, title: string) => ({ id, slug: id, title });
const feeds = [
  { ...ref("f1", "Audicle"), is_default: true },
  { ...ref("f2", "Tech Reads"), is_default: false },
];

function renderWidget() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <FeedRulesWidget />
    </QueryClientProvider>
  );
}

let rules: { host: string; feed: ReturnType<typeof ref> }[];

beforeEach(() => {
  rules = [{ host: "example.com", feed: ref("f2", "Tech Reads") }];
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/feeds") return Promise.resolve(feeds);
    if (path === "/api/v1/feed-rules" && init?.method === "PUT") {
      const sent = JSON.parse(init.body!).rules as { host: string; feed: string }[];
      rules = sent.map((r) => ({ host: r.host, feed: ref(r.feed, r.feed === "f1" ? "Audicle" : "Tech Reads") }));
      return Promise.resolve({ rules });
    }
    if (path === "/api/v1/feed-rules") return Promise.resolve({ rules });
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
});

describe("Feed rules settings", () => {
  it("loads the table, then adds a rule and saves the whole set with PUT", async () => {
    const user = userEvent.setup();
    renderWidget();
    expect(await screen.findByLabelText("Host for rule 1")).toHaveValue("example.com");
    expect(screen.getByLabelText("Feed for rule 1")).toHaveValue("f2");
    expect(screen.getByRole("button", { name: "Save rules" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Add rule" }));
    await user.type(screen.getByLabelText("Host for rule 2"), "news.test");
    await user.selectOptions(screen.getByLabelText("Feed for rule 2"), "f1");
    await user.click(screen.getByRole("button", { name: "Save rules" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feed-rules", {
        method: "PUT",
        body: JSON.stringify({
          rules: [
            { host: "example.com", feed: "f2" },
            { host: "news.test", feed: "f1" },
          ],
        }),
      })
    );
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save rules" })).toBeDisabled();
  });

  it("removes a rule and saves the remainder", async () => {
    const user = userEvent.setup();
    renderWidget();
    await user.click(await screen.findByRole("button", { name: "Remove rule for example.com" }));
    expect(screen.getByText(/No rules/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save rules" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feed-rules", {
        method: "PUT",
        body: JSON.stringify({ rules: [] }),
      })
    );
  });

  it("shows the server's message for a bad host and keeps the draft", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/api/v1/feeds") return Promise.resolve(feeds);
      if (init?.method === "PUT") {
        return Promise.reject(new ApiError(400, { error: "invalid host: not a domain", status: 400 }));
      }
      return Promise.resolve({ rules });
    });
    renderWidget();
    const host = await screen.findByLabelText("Host for rule 1");
    await user.clear(host);
    await user.type(host, "not a host");
    await user.click(screen.getByRole("button", { name: "Save rules" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid host: not a domain");
    expect(screen.getByLabelText("Host for rule 1")).toHaveValue("not a host");
  });
});
