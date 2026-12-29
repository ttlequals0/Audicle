import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import AudioPlayer, { purgeLegacyPlayerEntries } from "./AudioPlayer";

afterEach(() => {
  cleanup();
  localStorage.clear();
});

beforeEach(() => {
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(function (this: HTMLMediaElement) {
    this.dispatchEvent(new Event("pause"));
  });
});

function keyFor(revision: string): string {
  return `audicle:player:${encodeURIComponent(revision)}`;
}

function setMetadata(audio: HTMLAudioElement, duration: number): void {
  Object.defineProperty(audio, "duration", { configurable: true, value: duration });
  Object.defineProperty(audio, "readyState", { configurable: true, value: 1 });
  Object.defineProperty(audio, "currentTime", { configurable: true, writable: true, value: 0 });
  fireEvent.loadedMetadata(audio);
}

describe("AudioPlayer", () => {
  it("restores a saved position and speed, skips by 15 seconds, and clears position on completion", async () => {
    const user = userEvent.setup();
    const src = "/media/42.mp3";
    const revision = "42:updated-at-1";
    localStorage.setItem(keyFor(revision), JSON.stringify({ rate: 1.5, current: 20 }));
    const { container, unmount } = render(
      <AudioPlayer src={src} context="Morning news" persistenceKey={revision} />
    );
    const audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    expect(audio.currentTime).toBe(20);

    await user.click(screen.getByRole("button", { name: "Playback speed 1.5 times Morning news. Change speed" }));
    expect(audio.playbackRate).toBe(2);
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).rate).toBe(2);

    await user.click(screen.getByRole("button", { name: "Forward 15 seconds Morning news" }));
    expect(audio.currentTime).toBe(35);
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(35);

    fireEvent.ended(audio);
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(0);
    unmount();
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(0);
  });

  it("uses separate playback state for a new episode revision", () => {
    const src = "/media/42.mp3";
    const firstRevision = "42:updated-at-1";
    const secondRevision = "42:updated-at-2";
    localStorage.setItem(keyFor(firstRevision), JSON.stringify({ rate: 1.5, current: 20 }));
    localStorage.setItem(keyFor(secondRevision), JSON.stringify({ rate: 0.75, current: 55 }));
    const { container, rerender } = render(
      <AudioPlayer src={src} persistenceKey={firstRevision} />
    );
    const audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    expect(audio.currentTime).toBe(20);

    rerender(<AudioPlayer src={src} persistenceKey={secondRevision} />);
    const nextAudio = container.querySelector("audio")!;
    expect(nextAudio).not.toBe(audio);
    setMetadata(nextAudio, 120);
    expect(nextAudio.currentTime).toBe(55);
    expect(nextAudio.playbackRate).toBe(0.75);
  });

  it("does not carry an old revision's loaded position into a revision with no saved state", () => {
    const src = "/media/42.mp3";
    const firstRevision = "42:updated-at-1";
    const secondRevision = "42:updated-at-2";
    const { container, rerender } = render(
      <AudioPlayer src={src} persistenceKey={firstRevision} />
    );
    const firstAudio = container.querySelector("audio")!;
    setMetadata(firstAudio, 120);
    Object.defineProperty(firstAudio, "currentTime", { configurable: true, writable: true, value: 48 });

    rerender(<AudioPlayer src={src} persistenceKey={secondRevision} />);

    const secondAudio = container.querySelector("audio")!;
    expect(secondAudio).not.toBe(firstAudio);
    setMetadata(secondAudio, 120);
    expect(secondAudio.currentTime).toBe(0);
  });

  it("preserves the saved resume point when unmounted or changing speed before metadata", async () => {
    const user = userEvent.setup();
    const src = "/media/42.mp3";
    const revision = "42:updated-at-1";
    localStorage.setItem(keyFor(revision), JSON.stringify({ rate: 1, current: 32 }));
    const { unmount } = render(
      <AudioPlayer src={src} persistenceKey={revision} />
    );

    await user.click(screen.getByRole("button", { name: /Playback speed/ }));
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(32);
    unmount();
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(32);
  });

  it("throttles slider storage writes and flushes the final seek on blur", () => {
    const src = "/media/42.mp3";
    const revision = "42:updated-at-1";
    const { container } = render(<AudioPlayer src={src} persistenceKey={revision} />);
    const audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    const writes = vi.spyOn(Storage.prototype, "setItem");
    const seek = screen.getByRole("slider");

    fireEvent.change(seek, { target: { value: "40" } });
    fireEvent.change(seek, { target: { value: "50" } });
    expect(writes).toHaveBeenCalledTimes(1);
    Object.defineProperty(audio, "currentTime", { configurable: true, writable: true, value: 51 });
    fireEvent.blur(seek);

    expect(writes).toHaveBeenCalledTimes(2);
    expect(JSON.parse(localStorage.getItem(keyFor(revision))!).current).toBe(51);
  });

  it("does not flush a pending seek into the next revision's storage", async () => {
    const user = userEvent.setup();
    const src = "/media/42.mp3";
    const firstRevision = "42:updated-at-1";
    const secondRevision = "42:updated-at-2";
    localStorage.setItem(keyFor(firstRevision), JSON.stringify({ rate: 1, current: 20 }));
    localStorage.setItem(keyFor(secondRevision), JSON.stringify({ rate: 1, current: 10 }));
    const { container, rerender } = render(
      <AudioPlayer src={src} persistenceKey={firstRevision} />
    );
    let audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    await user.click(screen.getByRole("button", { name: /Playback speed/ }));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "45" } });

    rerender(<AudioPlayer src={src} persistenceKey={secondRevision} />);
    audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    fireEvent.blur(screen.getByRole("slider"));

    expect(JSON.parse(localStorage.getItem(keyFor(secondRevision))!).current).toBe(10);
  });

  it("announces play rejection and keeps working if browser storage is blocked", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValueOnce(new Error("blocked"));
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Storage disabled", "SecurityError");
    });
    render(<AudioPlayer src="/media/42.mp3" context="Morning news" persistenceKey="42:updated" />);

    await user.click(screen.getByRole("button", { name: "Play Morning news" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to play Morning news.");
    await user.click(screen.getByRole("button", { name: "Forward 15 seconds Morning news" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Playback speed/ })).toBeEnabled());
  });

  it("never puts the feed key in a storage key or value", async () => {
    const user = userEvent.setup();
    const feedKey = "a".repeat(64);
    const { container } = render(
      <AudioPlayer src={`/media/ep1.mp3?key=${feedKey}`} persistenceKey="ep1:updated" />
    );
    const audio = container.querySelector("audio")!;
    setMetadata(audio, 120);
    audio.currentTime = 30;
    fireEvent.pause(audio);
    await user.click(screen.getByRole("button", { name: /1x|speed/i }));
    const dump = Object.keys(localStorage).concat(Object.values(localStorage)).join("\n");
    expect(Object.keys(localStorage).length).toBeGreaterThan(0);
    expect(dump).not.toContain(feedKey);
    expect(dump).not.toMatch(/key(=|%3D)/i);
  });

  it("removes stored entries from older versions that contain a feed key", () => {
    const feedKey = "b".repeat(64);
    const old = `audicle:player:${encodeURIComponent(`/media/ep1.mp3?key=${feedKey}`)}:ep1`;
    localStorage.setItem(old, JSON.stringify({ rate: 1, current: 5 }));
    localStorage.setItem("audicle:player:ep2%3Aupdated", JSON.stringify({ rate: 1, current: 9 }));
    localStorage.setItem("unrelated", "keep");
    purgeLegacyPlayerEntries();
    expect(localStorage.getItem(old)).toBeNull();
    expect(localStorage.getItem("audicle:player:ep2%3Aupdated")).not.toBeNull();
    expect(localStorage.getItem("unrelated")).toBe("keep");
  });

  describe("chapters", () => {
    const DOC = {
      version: "1.2.0",
      chapters: [
        { startTime: 60, title: "Second" },
        { startTime: 0, title: "Intro" },
        { startTime: -5, title: "Negative" },
        { startTime: "9", title: "String time" },
        { startTime: 30, title: 7 },
        { startTime: 3700, title: "Long" },
      ],
    };

    function mockChapters(body: unknown = DOC, ok = true) {
      return vi.spyOn(globalThis, "fetch").mockImplementation(
        async () =>
          new Response(JSON.stringify(body), {
            status: ok ? 200 : 500,
            headers: { "Content-Type": "application/json" },
          })
      );
    }

    function setup(chaptersUrl: string | null = "/media/42.chapters.json?key=abc") {
      const view = render(
        <AudioPlayer src="/media/42.mp3" persistenceKey="42:u" chaptersUrl={chaptersUrl ?? undefined} context="Show" />
      );
      const audio = view.container.querySelector("audio")!;
      setMetadata(audio, 4000);
      return { ...view, audio };
    }

    function at(audio: HTMLAudioElement, seconds: number) {
      Object.defineProperty(audio, "currentTime", { configurable: true, writable: true, value: seconds });
      fireEvent.timeUpdate(audio);
    }

    it("shows no chapter bar without a chapters url", () => {
      const fetchMock = mockChapters();
      setup(null);
      expect(screen.queryByRole("button", { name: "Next chapter" })).toBeNull();
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it("fetches once on first play, as given, and never again on later opens", async () => {
      const user = userEvent.setup();
      const fetchMock = mockChapters();
      setup();
      expect(fetchMock).not.toHaveBeenCalled();
      await user.click(screen.getByRole("button", { name: "Play Show" }));
      await screen.findByRole("button", { name: /1\/3\s*Intro/ });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls[0][0]).toBe("/media/42.chapters.json?key=abc");
      expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: "include" });
      await user.click(screen.getByRole("button", { name: /1\/3\s*Intro/ }));
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("fetches when the list is opened before any play", async () => {
      const user = userEvent.setup();
      const fetchMock = mockChapters();
      setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      expect(await screen.findByRole("list", { name: "Chapters" })).toBeInTheDocument();
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it("drops malformed entries, sorts, and formats start times", async () => {
      const user = userEvent.setup();
      mockChapters();
      setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      const rows = await screen.findAllByRole("button", { name: /^\d\./ });
      expect(rows.map((r) => r.textContent)).toEqual(["1.Intro0:00", "2.Second1:00", "3.Long1:01:40"]);
    });

    it("shows the count before the first chapter and the title inside one", async () => {
      const user = userEvent.setup();
      mockChapters({ chapters: [{ startTime: 10, title: "Start" }, { startTime: 100, title: "Later" }] });
      const { audio } = setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      expect(await screen.findByRole("button", { name: "2 chapters" })).toBeInTheDocument();
      at(audio, 20);
      expect(screen.getByRole("button", { name: /1\/2\s*Start/ })).toBeInTheDocument();
    });

    it("marks the current row, seeks on click, closes, and restores focus", async () => {
      const user = userEvent.setup();
      mockChapters();
      const { audio } = setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      await screen.findByRole("list", { name: "Chapters" });
      at(audio, 70);
      const current = screen.getAllByRole("button", { name: /^\d\./ }).find((b) => b.getAttribute("aria-current") === "true")!;
      expect(current).toHaveTextContent("Second");
      await user.click(screen.getByRole("button", { name: /^3\./ }));
      expect(audio.currentTime).toBe(3700);
      expect(screen.queryByRole("list", { name: "Chapters" })).toBeNull();
      expect(screen.getByRole("button", { name: /3\/3/ })).toHaveFocus();
    });

    it("closes on Escape and on an outside click", async () => {
      const user = userEvent.setup();
      mockChapters();
      setup();
      const trigger = screen.getByRole("button", { name: "Chapters" });
      await user.click(trigger);
      await screen.findByRole("list", { name: "Chapters" });
      await user.keyboard("{Escape}");
      expect(screen.queryByRole("list", { name: "Chapters" })).toBeNull();
      expect(screen.getByRole("button", { name: /1\/3\s*Intro/, expanded: false })).toHaveFocus();
      await user.click(screen.getByRole("button", { name: /1\/3\s*Intro/ }));
      await screen.findByRole("list", { name: "Chapters" });
      await user.click(document.body);
      expect(screen.queryByRole("list", { name: "Chapters" })).toBeNull();
    });

    it("previous restarts after 3 seconds, else goes back; next advances; ends are disabled", async () => {
      const user = userEvent.setup();
      mockChapters();
      const { audio } = setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      await screen.findByRole("list", { name: "Chapters" });
      await user.keyboard("{Escape}");
      const prev = screen.getByRole("button", { name: "Previous chapter" });
      const next = screen.getByRole("button", { name: "Next chapter" });

      at(audio, 2);
      expect(prev).toBeDisabled();
      expect(next).toBeEnabled();

      at(audio, 65);
      await user.click(prev);
      expect(audio.currentTime).toBe(60);
      at(audio, 62.5);
      await user.click(prev);
      expect(audio.currentTime).toBe(0);
      at(audio, 62.5);
      await user.click(next);
      expect(audio.currentTime).toBe(3700);
      at(audio, 3800);
      expect(next).toBeDisabled();
    });

    it("draws non-focusable tick marks for chapter starts after the first", async () => {
      const user = userEvent.setup();
      mockChapters();
      const { container } = setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      await screen.findByRole("list", { name: "Chapters" });
      const ticks = container.querySelectorAll(".audio-tick");
      expect(ticks).toHaveLength(2);
      ticks.forEach((t) => {
        expect(t).toHaveAttribute("aria-hidden", "true");
        expect(t).not.toHaveAttribute("tabindex");
      });
    });

    it("reports a load failure and retries", async () => {
      const user = userEvent.setup();
      const fetchMock = mockChapters({}, false);
      setup();
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      expect(await screen.findByText("Could not load chapters.")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Next chapter" })).toBeNull();
      fetchMock.mockImplementation(async () => new Response(JSON.stringify(DOC), { status: 200, headers: { "Content-Type": "application/json" } })
      );
      await user.click(screen.getByRole("button", { name: "Retry chapters" }));
      expect(await screen.findByRole("button", { name: "Next chapter" })).toBeInTheDocument();
      expect(screen.queryByText("Could not load chapters.")).toBeNull();
      expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it("disables chapter rows until the metadata is known", async () => {
      const user = userEvent.setup();
      mockChapters();
      render(<AudioPlayer src="/media/42.mp3" persistenceKey="42:u" chaptersUrl="/media/42.chapters.json" />);
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      const rows = await screen.findAllByRole("button", { name: /^\d\./ });
      rows.forEach((row) => expect(row).toBeDisabled());
    });

    it("keeps the duration when a seek lands before the metadata", () => {
      const { container } = render(<AudioPlayer src="/media/42.mp3" persistenceKey="42:u" context="Show" />);
      const audio = container.querySelector("audio")!;
      fireEvent.click(screen.getByRole("button", { name: "Forward 15 seconds Show" }));
      setMetadata(audio, 4000);
      expect(screen.getByText(/\/1:06:40/)).toBeInTheDocument();
      expect(screen.getByRole("slider", { name: "Seek Show" })).toHaveAttribute("max", "4000");
    });

    it("keeps loaded chapters when only the revision or feed key changes, drops them for another episode", async () => {
      const user = userEvent.setup();
      const fetchMock = mockChapters();
      const view = render(
        <AudioPlayer src="/media/42.mp3" persistenceKey="42:a" chaptersUrl="/media/42.chapters.json?key=one" />
      );
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      await screen.findByRole("list", { name: "Chapters" });
      view.rerender(
        <AudioPlayer src="/media/42.mp3" persistenceKey="42:b" chaptersUrl="/media/42.chapters.json?key=two" />
      );
      expect(screen.getByRole("button", { name: /1\/3\s*Intro/ })).toBeInTheDocument();
      view.rerender(
        <AudioPlayer src="/media/43.mp3" persistenceKey="43:a" chaptersUrl="/media/43.chapters.json?key=two" />
      );
      expect(screen.getByRole("button", { name: "Chapters" })).toBeInTheDocument();
      expect(fetchMock.mock.calls.every(([url]) => String(url).includes("42.chapters"))).toBe(true);
    });

    it("sets aria-controls only while the list is open", async () => {
      const user = userEvent.setup();
      mockChapters();
      setup();
      const trigger = screen.getByRole("button", { name: "Chapters" });
      expect(trigger).not.toHaveAttribute("aria-controls");
      await user.click(trigger);
      const list = await screen.findByRole("list", { name: "Chapters" });
      expect(trigger).toHaveAttribute("aria-controls", list.id);
    });

    it("Escape closes only the open chapter list; other handlers still see it when closed", async () => {
      const user = userEvent.setup();
      mockChapters();
      setup();
      const other = vi.fn();
      window.addEventListener("keydown", other);
      await user.keyboard("{Escape}");
      expect(other).toHaveBeenCalledTimes(1);
      await user.click(screen.getByRole("button", { name: "Chapters" }));
      await screen.findByRole("list", { name: "Chapters" });
      other.mockClear();
      await user.keyboard("{Escape}");
      expect(screen.queryByRole("list", { name: "Chapters" })).toBeNull();
      expect(other).not.toHaveBeenCalled();
      window.removeEventListener("keydown", other);
    });
  });
});
