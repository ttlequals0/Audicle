import { describe, expect, it } from "vitest";
import { currentChapterIndex } from "./chapters";

const CHAPTERS = [
  { startTime: 0, title: "Intro" },
  { startTime: 60, title: "Second" },
];

describe("currentChapterIndex", () => {
  it("is -1 before the first chapter", () => {
    expect(currentChapterIndex([{ startTime: 10, title: "A" }], 5)).toBe(-1);
  });

  it("reports a chapter once the playhead is within 0.25 s of its start", () => {
    expect(currentChapterIndex(CHAPTERS, 59.8)).toBe(1);
    expect(currentChapterIndex(CHAPTERS, 59.75)).toBe(1);
  });

  it("does not report a chapter further than the tolerance before its start", () => {
    expect(currentChapterIndex(CHAPTERS, 59.7)).toBe(0);
  });
});
