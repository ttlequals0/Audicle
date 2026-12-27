import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedsWidget from "./FeedsSettings";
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

const INHERITABLE = [
  "description",
  "author",
  "email",
  "language",
  "category",
  "artwork_url",
  "explicit",
  "auth_enabled",
  "retention_days",
];

const base = {
  description: "Default description",
  author: "Default Author",
  email: "me@example.test",
  language: "en",
  category: "Technology",
  artwork_url: "",
  explicit: false,
  auth_enabled: false,
  retention_days: 90,
  episode_count: 3,
  created_at: "2026-01-01T00:00:00Z",
};
const defaultFeed = {
  ...base,
  id: "f1",
  slug: "audicle",
  is_default: true,
  title: "Audicle",
  inherited: [],
  feed_url: "https://feeds.test/rss/audicle.xml",
};
const tech = {
  ...base,
  id: "f2",
  slug: "tech-reads",
  is_default: false,
  title: "Tech Reads",
  inherited: INHERITABLE,
  feed_url: "https://feeds.test/rss/tech-reads.xml",
};

let feeds: unknown[];
let auth: { enabled: boolean; key: string | null; keyed_feed_url: string | null };

const calls = (method: string) =>
  apiMock.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === method);

function renderWidget() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <FeedsWidget />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  feeds = [defaultFeed, tech];
  auth = { enabled: false, key: null, keyed_feed_url: null };
  apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) => {
    if (path === "/api/v1/feeds" && !init?.method) return Promise.resolve(feeds);
    if (path.endsWith("/auth") && !init?.method) return Promise.resolve(auth);
    if (init?.method === "PUT" && path.endsWith("/auth")) {
      auth = { enabled: JSON.parse(init.body!).enabled, key: "k3y", keyed_feed_url: "https://feeds.test/rss/tech-reads.xml?key=k3y" };
      return Promise.resolve(auth);
    }
    if (init?.method === "PATCH") {
      const body = JSON.parse(init.body!);
      const inherited = tech.inherited.filter((k) => !(k in body) || body[k] === null);
      return Promise.resolve({ ...tech, ...body, inherited });
    }
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
  vi.unstubAllGlobals();
});

async function openFeed(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.click(await screen.findByRole("button", { name: `Edit feed ${title}` }));
}

describe("Feeds settings", () => {
  it("lists feeds with counts and marks the default", async () => {
    renderWidget();
    expect(await screen.findByText("Tech Reads")).toBeInTheDocument();
    expect(screen.getByText("Default")).toBeInTheDocument();
    expect(screen.getAllByText(/3 episodes/)).toHaveLength(2);
  });

  it("creates a feed from a title and opens it for editing", async () => {
    const user = userEvent.setup();
    const created = { ...tech, id: "f3", title: "Long Reads", slug: "long-reads" };
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/api/v1/feeds" && init?.method === "POST") {
        feeds = [...feeds, created];
        return Promise.resolve(created);
      }
      if (path === "/api/v1/feeds") return Promise.resolve(feeds);
      return Promise.resolve(auth);
    });
    renderWidget();
    await user.click(await screen.findByRole("button", { name: "Add feed" }));
    await user.type(screen.getByLabelText("New feed title"), "Long Reads");
    await user.click(screen.getByRole("button", { name: "Create feed" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds", {
        method: "POST",
        body: JSON.stringify({ title: "Long Reads" }),
      })
    );
    expect(await screen.findByRole("button", { name: "Close feed Long Reads" })).toBeInTheDocument();
  });

  it("shows the default value as a placeholder for an inherited field", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    const author = screen.getByLabelText("Author");
    expect(author).toHaveValue("");
    expect(author).toHaveAttribute("placeholder", "Default Author");
    expect(screen.queryByRole("button", { name: /Use the default feed's author/ })).not.toBeInTheDocument();
  });

  it("sends only the overridden field, then null when it is reset to inherit", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.type(screen.getByLabelText("Author"), "Ada");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(1));
    expect(calls("PATCH")[0][0]).toBe("/api/v1/feeds/f2");
    expect(JSON.parse(calls("PATCH")[0][1].body)).toEqual({ author: "Ada" });

    // The saved feed now owns the field; resetting it sends null.
    await user.click(await screen.findByRole("button", { name: /Use the default feed's author/ }));
    expect(screen.getByLabelText("Author")).toHaveValue("");
    expect(screen.getByLabelText("Author")).toHaveAttribute("placeholder", "Default Author");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(2));
    expect(JSON.parse(calls("PATCH")[1][1].body)).toEqual({ author: null });
  });

  it("offers no reset on the default feed and edits it through the feeds API", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Audicle");
    expect(screen.queryByRole("button", { name: /Use the default feed's/ })).not.toBeInTheDocument();
    await user.clear(screen.getByLabelText("Author"));
    await user.type(screen.getByLabelText("Author"), "Me");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(1));
    expect(calls("PATCH")[0][0]).toBe("/api/v1/feeds/f1");
    expect(calls("PATCH").some(([path]) => path === "/api/v1/settings")).toBe(false);
  });

  it("sends the retention override as a number", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.type(screen.getByLabelText("Episode retention (days)"), "30");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(1));
    expect(JSON.parse(calls("PATCH")[0][1].body)).toEqual({ retention_days: 30 });
  });

  it("turns the access key on through the feed's auth route", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.click(await screen.findByRole("switch", { name: "Require a key for Tech Reads" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds/f2/auth", {
        method: "PUT",
        body: JSON.stringify({ enabled: true }),
      })
    );
    expect(await screen.findByDisplayValue("https://feeds.test/rss/tech-reads.xml?key=k3y")).toBeInTheDocument();
  });

  it("recreates a feed only after confirmation", async () => {
    const user = userEvent.setup();
    const confirmMock = vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    vi.stubGlobal("confirm", confirmMock);
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.click(screen.getByRole("button", { name: "Recreate feed" }));
    expect(calls("POST")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Recreate feed" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds/f2/recreate?confirm=true", { method: "POST" })
    );
  });

  it("disables delete for the default feed", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Audicle");
    expect(screen.getByText("The default feed cannot be deleted.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete feed and episodes" })).toBeDisabled();
  });

  it("requires typing the title to delete, and shows the server's in-flight message", async () => {
    const user = userEvent.setup();
    const message = "feed has jobs in flight; wait for them to finish";
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "DELETE") return Promise.reject(new ApiError(409, { error: message, status: 409 }));
      if (path === "/api/v1/feeds") return Promise.resolve(feeds);
      return Promise.resolve(auth);
    });
    renderWidget();
    await openFeed(user, "Tech Reads");
    const del = screen.getByRole("button", { name: "Delete feed and episodes" });
    expect(del).toBeDisabled();
    await user.type(screen.getByLabelText(/Type "Tech Reads" to confirm/), "Tech Rea");
    expect(del).toBeDisabled();
    await user.type(screen.getByLabelText(/Type "Tech Reads" to confirm/), "ds");
    expect(del).toBeEnabled();
    await user.click(del);
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds/f2?confirm=true", { method: "DELETE" });
  });

  it("shows the server's message when a save is rejected", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "PATCH") {
        return Promise.reject(new ApiError(409, { error: "another feed already uses that address", status: 409 }));
      }
      if (path === "/api/v1/feeds") return Promise.resolve(feeds);
      return Promise.resolve(auth);
    });
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.clear(screen.getByLabelText("Title"));
    await user.type(screen.getByLabelText("Title"), "Audicle 2");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    const alert = await within(screen.getByRole("button", { name: "Save feed" }).parentElement!).findByRole("alert");
    expect(alert).toHaveTextContent("another feed already uses that address");
  });
});
