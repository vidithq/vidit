import { describe, expect, it } from "vitest";

import {
  EMPTY_FILTERS,
  anyActive,
  offeredDates,
  dayCounts,
  inWindow,
  offeredDimensions,
  scopeState,
  showScope,
  type FilterState,
} from "./filters";

const state = (patch: Partial<FilterState>): FilterState => ({ ...EMPTY_FILTERS, ...patch });

describe("the filter model", () => {
  it("offers each surface the dimensions its data serves, in one order", () => {
    expect(offeredDimensions("map", [])).toEqual([
      "show",
      "conflict",
      "tags",
      "captureDevice",
      "role",
      "media",
      "author",
      "approved",
      "approvedBy",
    ]);
    expect(offeredDimensions("feed", [])).toEqual([
      "show",
      "conflict",
      "tags",
      "captureDevice",
      "role",
      "media",
      "following",
      "author",
      "approved",
      "approvedBy",
    ]);
    expect(offeredDimensions("search", [])).not.toContain("following");
  });

  it("offers on search only what the picked kinds answer once no event is listed", () => {
    expect(offeredDimensions("search", ["case"])).toEqual(["show", "tags", "author"]);
    expect(offeredDimensions("search", ["site"])).toEqual(["show", "author"]);
    expect(offeredDimensions("search", ["source"])).toEqual([
      "show",
      "tags",
      "sourceStatus",
      "captureDevice",
      "media",
      "author",
    ]);
    expect(offeredDimensions("search", ["assist"])).toEqual(["show", "media", "author"]);
    expect(offeredDates("search", ["assist"])).toEqual(["added"]);
    expect(offeredDates("search", ["assist", "draft"])).toEqual(["eventDate", "added"]);
    expect(offeredDimensions("search", ["user"])).toEqual(["show"]);
    expect(offeredDimensions("search", ["geolocated", "user"])).toContain("role");
    expect(offeredDimensions("search", ["geolocated"])).not.toContain("sourceStatus");
    expect(offeredDimensions("search", [])).toContain("sourceStatus");
    expect(offeredDates("search", ["case"])).toEqual([]);
    expect(offeredDates("search", ["draft"])).toEqual(["eventDate", "added"]);
    expect(offeredDates("map", ["site"])).toEqual(["eventDate", "added"]);
  });

  it("drops the values a pick no longer offers", () => {
    const scoped = scopeState(
      "search",
      state({
        show: ["case"],
        tags: ["drone"],
        sourceStatuses: ["draft"],
        roles: ["direct"],
        eventFrom: "2024-01-01",
      }),
    );
    expect(scoped).toEqual(state({ show: ["case"], tags: ["drone"] }));
  });

  it("follows the Show rule: nothing selected shows everything, a selection what it names", () => {
    expect(showScope([])).toEqual({ events: true, others: true });
    expect(showScope(["geolocated"])).toEqual({ events: true, others: false });
    expect(showScope(["site"])).toEqual({ events: false, others: true });
    expect(showScope(["site", "draft"])).toEqual({ events: true, others: true });
  });

  it("counts only what a surface offers as active", () => {
    expect(anyActive("map", state({ following: true }))).toBe(false);
    expect(anyActive("feed", state({ following: true }))).toBe(true);
  });

  it("counts days and keeps an unknown day inside any window", () => {
    expect(dayCounts(["2024-02-01", null, "2024-01-01", "2024-02-01"])).toEqual([
      { date: "2024-01-01", count: 1 },
      { date: "2024-02-01", count: 2 },
    ]);
    expect(inWindow(null, "2024-01-01", "2024-01-31")).toBe(true);
    expect(inWindow("2024-01-31", "2024-01-01", "2024-01-31")).toBe(true);
    expect(inWindow("2024-02-01", "", "2024-01-31")).toBe(false);
  });
});
