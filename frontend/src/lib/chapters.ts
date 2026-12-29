export interface PlayerChapter {
  startTime: number;
  title: string;
}

const PREV_CHAPTER_RESTART_SECONDS = 3;
// An MP3 decoder can land a seek slightly before the requested chapter start.
const CHAPTER_START_TOLERANCE_SECONDS = 0.25;

export function parseChapters(json: unknown): PlayerChapter[] {
  const list = (json as { chapters?: unknown } | null)?.chapters;
  if (!Array.isArray(list)) return [];
  return list
    .filter(
      (c): c is PlayerChapter =>
        typeof c?.startTime === "number" &&
        Number.isFinite(c.startTime) &&
        c.startTime >= 0 &&
        typeof c?.title === "string"
    )
    .map((c) => ({ startTime: c.startTime, title: c.title }))
    .sort((a, b) => a.startTime - b.startTime);
}

// Last chapter starting at or before the playhead (within a small tolerance); -1 before the first chapter.
export function currentChapterIndex(chapters: PlayerChapter[], time: number): number {
  let idx = -1;
  for (let i = 0; i < chapters.length && chapters[i].startTime <= time + CHAPTER_START_TOLERANCE_SECONDS; i++) idx = i;
  return idx;
}

// Restart the current chapter when more than 3 s in, else the previous one; null when at the start.
export function prevChapterTarget(chapters: PlayerChapter[], idx: number, time: number): number | null {
  if (idx < 0) return null;
  if (time - chapters[idx].startTime > PREV_CHAPTER_RESTART_SECONDS) return chapters[idx].startTime;
  return idx > 0 ? chapters[idx - 1].startTime : null;
}

export function nextChapterTarget(chapters: PlayerChapter[], idx: number): number | null {
  return chapters[idx + 1]?.startTime ?? null;
}
