import { describe, expect, it } from "vitest";
import { formatHoursMinutes, formatTimeAgo, formatUptime, statusTag } from "./format";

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

  it("shows a dash for a non-finite value and clamps negatives to zero", () => {
    expect(formatHoursMinutes(NaN)).toBe("-");
    expect(formatHoursMinutes(Infinity)).toBe("-");
    expect(formatHoursMinutes(-30)).toBe("0s");
    expect(formatHoursMinutes(-7200)).toBe("0s");
  });
});

describe("formatUptime", () => {
  it("formats days, hours and minutes", () => {
    expect(formatUptime(90_000)).toBe("1d 1h 0m");
  });

  it("shows a dash for a non-finite value and clamps negatives to zero", () => {
    expect(formatUptime(NaN)).toBe("-");
    expect(formatUptime(-500)).toBe("0m");
  });
});

describe("formatTimeAgo", () => {
  const now = Date.parse("2026-05-01T12:00:00Z");
  it("returns the value unchanged when the clock is not finite", () => {
    expect(formatTimeAgo("2026-05-01T11:00:00Z", NaN)).toBe("2026-05-01T11:00:00Z");
  });

  it.each([
    ["2026-05-01T11:59:50Z", "just now"],
    ["2026-05-01T12:00:30Z", "just now"],
    ["2026-05-01T11:59:00Z", "1 minute ago"],
    ["2026-05-01T11:57:00Z", "3 minutes ago"],
    ["2026-05-01T11:00:00Z", "1 hour ago"],
    ["2026-05-01T07:00:00Z", "5 hours ago"],
    ["2026-04-29T12:00:00Z", "2 days ago"],
  ])("formats %s as %s", (iso, text) => {
    expect(formatTimeAgo(iso, now)).toBe(text);
  });
  it("returns an unparseable value unchanged", () => {
    expect(formatTimeAgo("not a date", now)).toBe("not a date");
  });
});
