import { describe, expect, it } from "vitest";
import { formatHoursMinutes, statusTag } from "./format";

describe("statusTag", () => {
  it.each([
    ["done", "tag-done"],
    ["failed", "tag-failed"],
    ["cancelled", "tag-cancelled"],
    ["removed", "tag-cancelled"],
    ["processing", "tag-processing"],
    ["queued", "tag-queued"],
    ["not_queued", "tag-queued"],
  ])("maps %s to %s", (status, tag) => {
    expect(statusTag(status)).toBe(tag);
  });
});

describe("formatHoursMinutes", () => {
  it("shows seconds under a minute, then minutes and hours", () => {
    expect(formatHoursMinutes(9)).toBe("9s");
    expect(formatHoursMinutes(59.6)).toBe("1m");
    expect(formatHoursMinutes(90)).toBe("2m");
    expect(formatHoursMinutes(3720)).toBe("1h 2m");
  });
});
