import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import FeedsWidget from "./FeedsSettings";
import { ApiError } from "../lib/api";
import { feedRow, renderWithClient } from "../test/feedFixtures";

const { apiMock, postFormMock, authState } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  postFormMock: vi.fn(),
  authState: { status: { password_set: true } as { password_set: boolean } | null },
}));

vi.mock("../lib/auth", () => ({ useAuth: () => ({ status: authState.status }) }));

vi.mock("../lib/api", async () => ({
  ...(await vi.importActual<typeof import("../lib/api")>("../lib/api")),
  api: apiMock,
  postForm: postFormMock,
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

const defaultFeed = feedRow("f1", "Audicle", {
  slug: "audicle",
  is_default: true,
  episode_count: 3,
  feed_url: "https://feeds.test/rss/audicle.xml",
});
const tech = feedRow("f2", "Tech Reads", {
  slug: "tech-reads",
  inherited: INHERITABLE,
  episode_count: 3,
  feed_url: "https://feeds.test/rss/tech-reads.xml",
});

let feeds: unknown[];
let auth: { enabled: boolean; key: string | null; keyed_feed_url: string | null };

const calls = (method: string) =>
  apiMock.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === method);

const renderWidget = () =>
  renderWithClient(
    <MemoryRouter>
      <FeedsWidget />
    </MemoryRouter>
  );

beforeEach(() => {
  feeds = [defaultFeed, tech];
  authState.status = { password_set: true };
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
  postFormMock.mockReset();
  vi.unstubAllGlobals();
});

async function openFeed(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.click(await screen.findByRole("button", { name: `Edit feed ${title}` }));
}

const WARNING = /Feed keys are on, but this install has no admin password/;

describe("Feeds settings", () => {
  it("warns when a feed requires a key and no password is set", async () => {
    authState.status = { password_set: false };
    feeds = [defaultFeed, { ...tech, auth_enabled: true }];
    renderWidget();
    expect(await screen.findByText(WARNING)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set a password" })).toHaveAttribute(
      "href",
      "/settings?category=system&section=admin-access"
    );
  });

  it("warns when Culvert is on and no password is set", async () => {
    authState.status = { password_set: false };
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: RequestInit) =>
      path === "/api/v1/culvert" ? Promise.resolve({ enabled: true }) : base(path, init)
    );
    renderWidget();
    expect(await screen.findByText(WARNING)).toBeInTheDocument();
  });

  it("does not warn when a password is set", async () => {
    feeds = [defaultFeed, { ...tech, auth_enabled: true }];
    renderWidget();
    await screen.findByText("Tech Reads");
    expect(screen.queryByText(WARNING)).not.toBeInTheDocument();
  });

  it("does not warn when no feed requires a key", async () => {
    authState.status = { password_set: false };
    renderWidget();
    await screen.findByText("Tech Reads");
    expect(screen.queryByText(WARNING)).not.toBeInTheDocument();
  });

  it("lists feeds with counts and marks the default", async () => {
    renderWidget();
    expect(await screen.findByText("Tech Reads")).toBeInTheDocument();
    expect(screen.getByText("Default")).toBeInTheDocument();
    expect(screen.getAllByText(/3 episodes/)).toHaveLength(2);
  });

  it("keeps the Default badge outside the truncating title", async () => {
    renderWidget();
    const badge = await screen.findByText("Default");
    expect(badge.closest(".truncate")).toBeNull();
  });

  it("offers a copy menu and the remote QR only when the feed has a remote URL", async () => {
    const user = userEvent.setup();
    feeds = [defaultFeed, { ...tech, remote_feed_url: "https://relay.example.com/r/abc/tech-reads.xml?key=k" }];
    renderWidget();
    await openFeed(user, "Tech Reads");
    expect(await screen.findByRole("button", { name: "Copy URL for Tech Reads" })).toHaveAttribute("aria-haspopup", "menu");
    expect(screen.getByRole("button", { name: "Show QR code for the remote feed" })).toBeInTheDocument();
    expect(screen.queryByText("Local")).not.toBeInTheDocument();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("keeps a single Copy URL button and a local QR button without a remote URL", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    const copy = await screen.findByRole("button", { name: "Copy URL for Tech Reads" });
    expect(copy).not.toHaveAttribute("aria-haspopup");
    expect(screen.getByRole("button", { name: "Show QR code for the feed" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /remote feed/ })).not.toBeInTheDocument();
  });

  it("shows the key switch on and disabled while Culvert is on", async () => {
    const user = userEvent.setup();
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string; body?: string }) =>
      path === "/api/v1/culvert" ? Promise.resolve({ enabled: true }) : base(path, init)
    );
    renderWidget();
    await openFeed(user, "Tech Reads");
    const toggle = await screen.findByRole("switch", { name: "Require a key for Tech Reads" });
    await waitFor(() => expect(toggle).toBeDisabled());
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Culvert is on, so every feed requires a key.")).toBeInTheDocument();
  });

  it("does not fetch the access key of a feed with access off", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await screen.findByRole("switch", { name: "Require a key for Tech Reads" });
    expect(apiMock.mock.calls.some(([path]) => String(path).endsWith("/auth"))).toBe(false);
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

  it("rotates the feed key only after confirmation", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.click(await screen.findByRole("switch", { name: "Require a key for Tech Reads" }));
    await user.click(await screen.findByRole("button", { name: "Regenerate key" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(calls("POST")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Regenerate key" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Rotate key" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds/f2/auth/regenerate", { method: "POST" })
    );
  });

  it("recreates a feed only after confirmation", async () => {
    const user = userEvent.setup();
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.click(screen.getByRole("button", { name: "Recreate feed" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(calls("POST")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Recreate feed" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Recreate" }));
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

  it("shows the server's message when the artwork URL is refused", async () => {
    const user = userEvent.setup();
    apiMock.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "PATCH") {
        return Promise.reject(new ApiError(400, { error: "Artwork URL must be an absolute http or https URL with a host.", status: 400 }));
      }
      if (path === "/api/v1/feeds") return Promise.resolve(feeds);
      return Promise.resolve(auth);
    });
    renderWidget();
    await openFeed(user, "Tech Reads");
    await user.clear(screen.getByLabelText("Artwork URL"));
    await user.type(screen.getByLabelText("Artwork URL"), "example.com/a.jpg");
    await user.click(screen.getByRole("button", { name: "Save feed" }));
    const alert = await within(screen.getByRole("button", { name: "Save feed" }).parentElement!).findByRole("alert");
    expect(alert).toHaveTextContent("Artwork URL must be an absolute http or https URL with a host.");
  });

  describe("artwork", () => {
    it.each([
      ["upload", "Uploaded image"],
      ["url", "Artwork URL"],
      ["default_feed_upload", "Default feed's uploaded image"],
      ["default_feed_url", "Default feed's artwork URL"],
      ["builtin", "Fallback cover"],
    ] as const)("says where a %s image comes from", async (source, text) => {
      const user = userEvent.setup();
      feeds = [defaultFeed, { ...tech, artwork_source: source }];
      renderWidget();
      await openFeed(user, "Tech Reads");
      expect(await screen.findByText(`In use: ${text}`)).toBeInTheDocument();
    });

    it("previews the image in use and notes that an upload wins over the URL", async () => {
      const user = userEvent.setup();
      feeds = [defaultFeed, { ...tech, artwork_image_url: "/media/feed-art/f2-abc.jpg" }];
      renderWidget();
      await openFeed(user, "Tech Reads");
      expect(await screen.findByAltText("feed cover preview")).toHaveAttribute(
        "src",
        "/media/feed-art/f2-abc.jpg"
      );
      expect(screen.getByText(/uploaded image takes precedence/i)).toBeInTheDocument();
    });

    it("posts the chosen file as multipart and refreshes the feeds", async () => {
      const user = userEvent.setup();
      postFormMock.mockResolvedValue({ ...tech, artwork_uploaded: true });
      renderWidget();
      await openFeed(user, "Tech Reads");
      const file = new File(["x"], "cover.png", { type: "image/png" });
      await user.upload(await screen.findByLabelText("Upload image"), file);
      await waitFor(() => expect(postFormMock).toHaveBeenCalledTimes(1));
      const [path, body] = postFormMock.mock.calls[0] as [string, FormData];
      expect(path).toBe("/api/v1/feeds/f2/artwork");
      expect(body.get("file")).toBe(file);
      expect(await screen.findByText("Image uploaded")).toBeInTheDocument();
    });

    it("shows the server's reason when the upload is rejected", async () => {
      const user = userEvent.setup();
      postFormMock.mockRejectedValue(new ApiError(400, "image is 300x300 px; each side must be at least 600 px"));
      renderWidget();
      await openFeed(user, "Tech Reads");
      await user.upload(
        await screen.findByLabelText("Upload image"),
        new File(["x"], "small.png", { type: "image/png" })
      );
      expect(await screen.findByRole("alert")).toHaveTextContent(/at least 600 px/);
    });

    it("offers removal only for an uploaded image and calls DELETE", async () => {
      const user = userEvent.setup();
      renderWidget();
      await openFeed(user, "Tech Reads");
      await screen.findByLabelText("Upload image");
      expect(screen.queryByRole("button", { name: "Remove uploaded image" })).not.toBeInTheDocument();
      cleanup();
      feeds = [defaultFeed, { ...tech, artwork_uploaded: true, artwork_source: "upload" }];
      renderWidget();
      await openFeed(user, "Tech Reads");
      await user.click(await screen.findByRole("button", { name: "Remove uploaded image" }));
      await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
      expect(calls("DELETE")[0][0]).toBe("/api/v1/feeds/f2/artwork");
    });
  });
});
