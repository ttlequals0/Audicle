import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import Feed from "./Feed";
import { ApiError } from "../lib/api";
import { feedRow, ref, renderWithClient } from "../test/feedFixtures";

const { apiMock, apiListMock } = vi.hoisted(() => ({ apiMock: vi.fn(), apiListMock: vi.fn() }));

vi.mock("../lib/api", async () => ({
  ...(await vi.importActual<typeof import("../lib/api")>("../lib/api")),
  api: apiMock,
  apiList: apiListMock,
}));
vi.mock("../components/AudioPlayer", () => ({
  default: ({ src }: { src: string }) => <span data-testid="player" data-src={src} />,
}));

const feedRowWith = (id: string, title: string, count: number, isDefault = false) =>
  feedRow(id, title, { is_default: isDefault, episode_count: count });
const episode = (id: string, title: string, feed: ReturnType<typeof ref>, over = {}) => ({
  id,
  title,
  author: null,
  original_url: `https://a.test/${id}`,
  audio_path: "x",
  audio_size_bytes: null,
  duration_secs: 60,
  pub_date: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  audio_url: `/media/${id}.mp3?key=k1`,
  artwork_url: `/media/default-k1.jpg`,
  transcript_url: `/media/${id}.vtt?key=k1`,
  chapters_url: null,
  text_url: null,
  source_type: "url",
  source_filename: null,
  voice_label: null,
  book_id: null,
  feed,
  ...over,
});

let feedList: ReturnType<typeof feedRow>[];
let episodes: ReturnType<typeof episode>[];

const renderFeed = () => renderWithClient(<Feed />);

const episodeUrls = () => apiListMock.mock.calls.map(([path]) => path as string);

beforeEach(() => {
  feedList = [feedRowWith("f1", "Audicle", 1, true), feedRowWith("f2", "Tech Reads", 1)];
  episodes = [
    episode("e1", "First story", ref("f1", "Audicle")),
    episode("e2", "Second story", ref("f2", "Tech Reads")),
  ];
  apiMock.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/api/v1/settings") return Promise.resolve({ feed_url: "https://feeds.test/f1.xml" });
    if (path === "/api/v1/feeds") return Promise.resolve(feedList);
    if (init?.method === "PATCH") {
      return Promise.resolve({ id: "e1", feed: ref("f2", "Tech Reads"), moved_episode_ids: ["e1"] });
    }
    return Promise.resolve({});
  });
  apiListMock.mockImplementation((path: string) => {
    const filter = /feed=([^&]+)/.exec(path)?.[1];
    const items = filter ? episodes.filter((e) => e.feed?.id === filter) : episodes;
    return Promise.resolve({ items, total: items.length });
  });
});

afterEach(() => {
  cleanup();
  apiMock.mockReset();
  apiListMock.mockReset();
  vi.restoreAllMocks();
});

describe("Feed page with several feeds", () => {
  it("lists every feed with its count and copies that feed's URL", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    renderFeed();
    const list = await screen.findByRole("list", { name: "Feeds" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[1]).toHaveTextContent("Tech Reads");
    expect(rows[1]).toHaveTextContent("1 episode");
    await user.click(within(rows[1]).getByRole("button", { name: "Copy URL for Tech Reads" }));
    expect(writeText).toHaveBeenCalledWith("https://feeds.test/f2.xml");
    vi.unstubAllGlobals();
  });

  it("puts the copy and QR controls on the feed row with no Local or Remote labels", async () => {
    feedList = [
      feedRowWith("f1", "Audicle", 1, true),
      feedRow("f2", "Tech Reads", { episode_count: 1, remote_feed_url: "https://relay.test/r/abc/rss/x.xml?key=k" }),
    ];
    renderFeed();
    const rows = within(await screen.findByRole("list", { name: "Feeds" })).getAllByRole("listitem");
    for (const row of rows) {
      expect(within(row).getByRole("button", { name: /^Copy URL for / })).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: /^Show QR code for the/ })).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: /^Show only / })).toBeInTheDocument();
    }
    expect(within(rows[1]).getByRole("button", { name: "Show QR code for the remote feed" })).toBeInTheDocument();
    expect(within(rows[0]).getByRole("button", { name: "Show QR code for the feed" })).toBeInTheDocument();
    expect(screen.queryByText("Local")).not.toBeInTheDocument();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("opens the QR popup for a feed without a remote URL, not inline in the card", async () => {
    const user = userEvent.setup();
    renderFeed();
    const list = await screen.findByRole("list", { name: "Feeds" });
    await user.click(within(list).getAllByRole("button", { name: "Show QR code for the feed" })[1]);
    const dialog = screen.getByRole("dialog", { name: "Add to your phone" });
    expect(dialog).toHaveTextContent("Tech Reads");
    expect(within(dialog).getByRole("img", { name: /QR code of the feed URL for Tech Reads/ })).toBeInTheDocument();
    expect(list).not.toContainElement(dialog);
  });

  it("opens on all feeds, then filters server-side by row and clears on a second tap", async () => {
    const user = userEvent.setup();
    renderFeed();
    expect(await screen.findByText("Second story")).toBeInTheDocument();
    expect(screen.getByText("First story")).toBeInTheDocument();
    expect(episodeUrls().every((p) => !p.includes("feed="))).toBe(true);

    const row = screen.getByRole("button", { name: "Show only Tech Reads" });
    expect(row).toHaveAttribute("aria-pressed", "false");
    await user.click(row);
    await waitFor(() => expect(screen.queryByText("First story")).not.toBeInTheDocument());
    expect(episodeUrls().some((p) => p.includes("feed=f2"))).toBe(true);
    expect(row).toHaveAttribute("aria-pressed", "true");

    await user.click(row);
    expect(await screen.findByText("First story")).toBeInTheDocument();
    expect(row).toHaveAttribute("aria-pressed", "false");
  });

  it("filters from an episode's feed tag and keeps search inside the filter", async () => {
    const user = userEvent.setup();
    renderFeed();
    await screen.findByText("First story");
    const article = screen.getByRole("article", { name: "Episode Second story" });
    await user.click(within(article).getByRole("button", { name: /Feed Tech Reads/ }));
    await waitFor(() => expect(screen.queryByText("First story")).not.toBeInTheDocument());
    await user.type(screen.getByLabelText("Search episodes"), "sec");
    await waitFor(() =>
      expect(episodeUrls().some((p) => p.includes("feed=f2") && p.includes("q=sec"))).toBe(true)
    );
  });

  it("asks with the episode title before deleting, and sends nothing on Cancel", async () => {
    const user = userEvent.setup();
    renderFeed();
    await screen.findByText("First story");
    await user.click(screen.getByRole("button", { name: "Delete First story" }));
    const dialog = screen.getByRole("dialog", { name: 'Delete episode "First story"?' });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(apiMock).not.toHaveBeenCalledWith("/api/v1/episodes/e1", { method: "DELETE" });
    await user.click(screen.getByRole("button", { name: "Delete First story" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/episodes/e1", { method: "DELETE" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("moves an episode with PATCH and refreshes the lists", async () => {
    const user = userEvent.setup();
    renderFeed();
    await screen.findByText("First story");
    await user.click(screen.getByRole("button", { name: "Redo actions for First story" }));
    await user.click(await screen.findByRole("menuitem", { name: /Move to feed/ }));
    const dialog = screen.getByRole("dialog", { name: /Move First story/ });
    expect(within(dialog).queryByRole("option", { name: "Audicle" })).not.toBeInTheDocument();
    const before = apiListMock.mock.calls.length;
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/v1/episodes/e1", {
        method: "PATCH",
        body: JSON.stringify({ feed: "f2" }),
      })
    );
    expect(await screen.findByText("moved 1 episode to Tech Reads")).toBeInTheDocument();
    await waitFor(() => expect(apiListMock.mock.calls.length).toBeGreaterThan(before));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("warns that a book chapter moves the whole book", async () => {
    episodes = [
      episode("e1", "Chapter 7", ref("f1", "Audicle"), {
        source_type: "upload",
        source_filename: "book.epub",
        original_url: "upload://abc/book.epub#chapter=7",
        book_id: "abc",
      }),
    ];
    const user = userEvent.setup();
    renderFeed();
    await user.click(await screen.findByRole("button", { name: "Redo actions for Chapter 7" }));
    await user.click(await screen.findByRole("menuitem", { name: /Move to feed/ }));
    expect(screen.getByText(/The whole book moves with it/)).toBeInTheDocument();
  });
});

describe("Feed row artwork", () => {
  const thumbs = () => document.querySelectorAll("ul[aria-label='Feeds'] .artwork-sm");

  it("shows each feed's artwork with empty alt, inside the single filter button", async () => {
    feedList = [
      { ...feedRowWith("f1", "Audicle", 1, true), artwork_image_url: "/media/feed-art/f1.jpg" },
      { ...feedRowWith("f2", "Tech Reads", 1), artwork_image_url: null as unknown as string },
    ];
    renderFeed();
    const btn = await screen.findByRole("button", { name: "Show only Audicle" });
    const img = btn.querySelector("img.artwork-sm") as HTMLImageElement;
    expect(img).toHaveAttribute("src", "/media/feed-art/f1.jpg");
    expect(img).toHaveAttribute("alt", "");
    expect(img).toHaveAttribute("width", "44");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(screen.getAllByRole("button", { name: /^Show only / })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Show only Tech Reads" })).toBeInTheDocument();
  });

  it("shows the placeholder for a missing URL and after an image error", async () => {
    feedList = [
      { ...feedRowWith("f1", "Audicle", 1, true), artwork_image_url: "/media/feed-art/f1.jpg" },
      { ...feedRowWith("f2", "Tech Reads", 1), artwork_image_url: null as unknown as string },
    ];
    renderFeed();
    await screen.findByRole("button", { name: "Show only Audicle" });
    expect(thumbs()).toHaveLength(2);
    expect(document.querySelectorAll("ul[aria-label='Feeds'] img.artwork-sm")).toHaveLength(1);
    expect(document.querySelectorAll("ul[aria-label='Feeds'] div.artwork-sm")).toHaveLength(1);
    fireEvent.error(document.querySelector("ul[aria-label='Feeds'] img.artwork-sm")!);
    expect(document.querySelectorAll("ul[aria-label='Feeds'] img.artwork-sm")).toHaveLength(0);
    expect(document.querySelectorAll("ul[aria-label='Feeds'] div.artwork-sm")).toHaveLength(2);
  });

  it("shows the thumbnail in the single-feed row", async () => {
    feedList = [{ ...feedRowWith("f1", "Audicle", 2, true), artwork_image_url: "/media/feed-art/f1.jpg" }];
    renderFeed();
    await screen.findByText("First story");
    await waitFor(() => expect(thumbs()).toHaveLength(1));
    expect(thumbs()[0]).toHaveAttribute("src", "/media/feed-art/f1.jpg");
    expect(screen.queryByRole("button", { name: /Show only/ })).not.toBeInTheDocument();
  });
});

describe("Feed page media links", () => {
  it("loads the URLs the API returns, keys included, and builds none itself", async () => {
    const user = userEvent.setup();
    episodes = [
      episode("e1", "First story", ref("f1", "Audicle"), {
        artwork_url: "/media/e1-k1.jpg",
        chapters_url: "/media/e1.chapters.json?key=k1",
        text_url: "/media/e1.txt?key=k1",
      }),
    ];
    renderFeed();
    expect(await screen.findByText("First story")).toBeInTheDocument();
    expect(screen.getByTestId("player")).toHaveAttribute("data-src", "/media/e1.mp3?key=k1");
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toHaveAttribute("src", "/media/e1-k1.jpg");
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toHaveAttribute("referrerpolicy", "no-referrer");
    await user.click(screen.getByRole("button", { name: /View/ }));
    const hrefs = screen.getAllByRole("menuitem").map((el) => el.getAttribute("href"));
    expect(hrefs).toEqual([
      "/media/e1.vtt?key=k1",
      "/media/e1.chapters.json?key=k1",
      "/media/e1.txt?key=k1",
    ]);
  });
});

describe("UI source", () => {
  it("builds no /media/ or /rss/ URL by hand", () => {
    // The API owns these URLs and returns them ready to load, keys included.
    const sources = import.meta.glob(
      ["./*.tsx", "../components/*.tsx", "!./*.test.tsx", "!../components/*.test.tsx"],
      { query: "?raw", import: "default", eager: true },
    ) as Record<string, string>;
    expect(Object.keys(sources).length).toBeGreaterThan(10);
    const offenders = Object.entries(sources)
      .filter(([, text]) => /["'`]\/(media|rss)\//.test(text))
      .map(([file]) => file);
    expect(offenders).toEqual([]);
  });
});

describe("Feed page with one feed", () => {
  beforeEach(() => {
    feedList = [feedRowWith("f1", "Audicle", 2, true)];
  });

  it("shows the single feed in the same row as a list: title, count, copy and QR, no filter or move action", async () => {
    const user = userEvent.setup();
    renderFeed();
    await screen.findByText("First story");
    await waitFor(() => expect(apiMock).toHaveBeenCalledWith("/api/v1/feeds"));
    await new Promise((resolve) => setTimeout(resolve, 20));
    const row = within(screen.getByRole("list", { name: "Feeds" })).getByRole("listitem");
    expect(within(row).getByText("Audicle")).toBeInTheDocument();
    expect(within(row).getByText("2 episodes")).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Copy URL for Audicle" })).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Show QR code for the feed" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show only Audicle/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Feed Audicle/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy feed URL" })).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: /Redo actions/ })[0]);
    expect(screen.queryByRole("menuitem", { name: /Move to feed/ })).not.toBeInTheDocument();
  });

  it("shows the copy menu and QR button when the feed has a Culvert address", async () => {
    feedList = [feedRow("f1", "Audicle", { is_default: true, remote_feed_url: "https://relay.test/r/abc/rss/x.xml?key=k" })];
    renderFeed();
    expect(await screen.findByRole("button", { name: "Show QR code for the remote feed" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy URL for Audicle" })).toHaveAttribute("aria-haspopup", "menu");
    expect(screen.queryByRole("button", { name: "Copy feed URL" })).not.toBeInTheDocument();
    expect(screen.queryByText("Local")).not.toBeInTheDocument();
    expect(screen.queryByText("Remote")).not.toBeInTheDocument();
  });

  it("falls back to default artwork before the green tile when an episode cover fails to load", async () => {
    episodes = [episode("e1", "With cover", ref("f1", "Audicle"), { artwork_path: "/data/media/e1.jpg", artwork_url: "/media/e1-k1.jpg" })];
    renderFeed();
    await screen.findByText("With cover");
    const img = document.querySelector("img.artwork:not(.artwork-sm)") as HTMLImageElement;
    expect(img).toHaveAttribute("src", "/media/e1-k1.jpg");
    fireEvent.error(img);
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toHaveAttribute("src", "/media/default.jpg");
    fireEvent.error(document.querySelector("img.artwork:not(.artwork-sm)")!);
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toBeNull();
    expect(document.querySelector("div.artwork:not(.artwork-sm)")).not.toBeNull();
  });

  it("retries the feed cover when feeds resolve after the episode cover already failed", async () => {
    let resolveFeeds!: (v: typeof feedList) => void;
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, init?: { method?: string }) =>
      path === "/api/v1/feeds" ? new Promise((r) => (resolveFeeds = r)) : base(path, init),
    );
    episodes = [episode("e1", "With cover", ref("f1", "Audicle"), { artwork_path: "/data/media/e1.jpg", artwork_url: "/media/e1-k1.jpg" })];
    renderFeed();
    await screen.findByText("With cover");
    fireEvent.error(document.querySelector("img.artwork:not(.artwork-sm)")!);
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toBeNull();
    expect(document.querySelector("div.artwork:not(.artwork-sm)")).not.toBeNull();
    resolveFeeds([{ ...feedRowWith("f1", "Audicle", 1, true), artwork_image_url: "/media/feed-art/f1.jpg" }]);
    await waitFor(() =>
      expect(document.querySelector("img.artwork:not(.artwork-sm)")).toHaveAttribute("src", "/media/e1-k1.jpg"),
    );
    fireEvent.error(document.querySelector("img.artwork:not(.artwork-sm)")!);
    expect(document.querySelector("img.artwork:not(.artwork-sm)")).toHaveAttribute("src", "/media/feed-art/f1.jpg");
  });
  describe("action errors", () => {
    const failWith = (match: string, err: ApiError) => {
      const base = apiMock.getMockImplementation()!;
      apiMock.mockImplementation((path: string, init?: { method?: string }) =>
        path.includes(match) && init?.method === "POST" ? Promise.reject(err) : base(path, init)
      );
    };
    const run = async (item: RegExp) => {
      const user = userEvent.setup();
      renderFeed();
      await screen.findByText("First story");
      await user.click(screen.getByRole("button", { name: "Redo actions for First story" }));
      await user.click(await screen.findByRole("menuitem", { name: item }));
      return user;
    };

    it("shows the server reason for a chapters 422", async () => {
      const reason =
        "This episode is 1:40 long. Chapters are generated for episodes of at least 3:00 (CHAPTERS_MIN_DURATION_SECS).";
      failWith(
        "/chapters",
        new ApiError(422, { error: reason, status: 422, details: { code: "episode_too_short" } })
      );
      await run(/Regenerate chapters/);
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent(`Chapter regeneration failed: ${reason}`);
    });

    it("falls back to the HTTP status when the server gave no reason", async () => {
      failWith("/chapters", new ApiError(500, ""));
      await run(/Regenerate chapters/);
      expect(await screen.findByRole("alert")).toHaveTextContent("Chapter regeneration failed (HTTP 500)");
    });

    it("keeps the already-queued text for a reprocess 409", async () => {
      failWith("/submit", new ApiError(409, { error: "duplicate", status: 409 }));
      const user = await run(/Reprocess article/);
      await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Reprocess" }));
      expect(await screen.findByRole("alert")).toHaveTextContent(
        "already queued or processing for that URL"
      );
    });

    it("shows the server reason for a chapters 409, not already queued", async () => {
      failWith("/chapters", new ApiError(409, { error: "transcript has no cues", status: 409 }));
      await run(/Regenerate chapters/);
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("Chapter regeneration failed: transcript has no cues");
      expect(alert).not.toHaveTextContent("already queued");
    });
  });
});
