import { describe, expect, it } from "vitest";

import { countLabel, formatDate, formatInstantOrDate, safeHostname, toDateUTC, toTimeUTC } from "@/lib/format";

describe("formatDate", () => {
  it("prints the UTC day of a date-only value in a zone west of UTC", () => {
    expect(new Date("2026-03-14").getTimezoneOffset()).toBeGreaterThan(0);
    expect(formatDate("2026-03-14")).toBe("14 Mar 2026");
  });

  it("prints the UTC day of an instant", () => {
    expect(formatDate("2026-03-14T02:00:00Z")).toBe("14 Mar 2026");
  });
});

describe("formatInstantOrDate", () => {
  it("shows the time when the instant is not midnight UTC", () => {
    expect(formatInstantOrDate("2026-01-13T08:12:00Z")).toBe("13 Jan 2026, 08:12 UTC");
  });

  it("shows the day alone at exactly 00:00:00 UTC", () => {
    expect(formatInstantOrDate("2026-01-13T00:00:00Z")).toBe("13 Jan 2026");
    expect(formatInstantOrDate("2026-01-13T02:00:00+02:00")).toBe("13 Jan 2026");
  });

  it("keeps the time for a value seconds past midnight", () => {
    expect(formatInstantOrDate("2026-01-13T00:00:30Z")).toBe("13 Jan 2026, 00:00 UTC");
  });

  it("renders an unparsable value as-is", () => {
    expect(formatInstantOrDate("not a date")).toBe("not a date");
  });
});

describe("safeHostname", () => {
  it("drops a leading www.", () => {
    expect(safeHostname("https://www.gettyimages.com/detail/123")).toBe("gettyimages.com");
  });

  it("keeps other subdomains", () => {
    expect(safeHostname("https://media.www.example.com/a")).toBe("media.www.example.com");
    expect(safeHostname("https://m.youtube.com/watch?v=1")).toBe("m.youtube.com");
  });

  it("returns a malformed value as-is", () => {
    expect(safeHostname("not a url")).toBe("not a url");
  });
});

describe("countLabel", () => {
  it("takes the singular for one and groups the thousands", () => {
    expect(countLabel(1, "result")).toBe("1 result");
    expect(countLabel(0, "result")).toBe("0 results");
    expect(countLabel(1284, "result")).toBe("1,284 results");
  });
});

describe("toDateUTC and toTimeUTC", () => {
  it("splits an ISO instant into UTC date and time parts", () => {
    expect(toDateUTC("2026-05-09T15:40:27Z")).toBe("2026-05-09");
    expect(toTimeUTC("2026-05-09T15:40:27Z")).toBe("15:40");
    expect(toDateUTC("2026-05-09T02:00:00+02:00")).toBe("2026-05-09");
    expect(toTimeUTC("2026-05-09T02:00:00+02:00")).toBe("00:00");
  });

  it("returns empty strings on null or unparseable values", () => {
    expect(toDateUTC(null)).toBe("");
    expect(toTimeUTC(null)).toBe("");
    expect(toDateUTC("not a date")).toBe("");
    expect(toTimeUTC("not a date")).toBe("");
  });
});
