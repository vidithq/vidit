import { describe, expect, it } from "vitest";

import {
  DIMENSIONS,
  EMPTY_FILTERS,
  anyActive,
  datesOffered,
  dayCounts,
  hasCoordsFilter,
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
      "locationGuess",
      "following",
      "author",
      "approved",
      "approvedBy",
    ]);
    expect(offeredDimensions("requests", [])).toEqual([
      "conflict",
      "tags",
      "captureDevice",
      "role",
      "media",
      "locationGuess",
      "author",
    ]);
    expect(offeredDimensions("search", [])).not.toContain("following");
  });

  it("offers on search only what the picked kinds answer once no event is listed", () => {
    expect(offeredDimensions("search", ["case"])).toEqual(["show", "tags", "author"]);
    expect(offeredDimensions("search", ["site"])).toEqual(["show", "author"]);
    expect(offeredDimensions("search", ["user"])).toEqual(["show"]);
    expect(offeredDimensions("search", ["geolocated", "user"])).toContain("role");
    expect(datesOffered("search", ["case"])).toBe(false);
    expect(datesOffered("search", ["requested"])).toBe(true);
    expect(datesOffered("map", ["site"])).toBe(true);
  });

  it("drops the values a pick no longer offers", () => {
    const scoped = scopeState(
      "search",
      state({ show: ["case"], tags: ["drone"], roles: ["direct"], eventFrom: "2024-01-01" }),
    );
    expect(scoped).toEqual(state({ show: ["case"], tags: ["drone"] }));
  });

  it("follows the Show rule: nothing selected shows everything, a selection what it names", () => {
    expect(showScope([])).toEqual({ events: true, others: true });
    expect(showScope(["geolocated"])).toEqual({ events: true, others: false });
    expect(showScope(["site"])).toEqual({ events: false, others: true });
    expect(showScope(["site", "detected"])).toEqual({ events: true, others: true });
  });

  it("counts only what a surface offers as active", () => {
    expect(anyActive("map", state({ following: true }))).toBe(false);
    expect(anyActive("feed", state({ following: true }))).toBe(true);
    expect(anyActive("requests", EMPTY_FILTERS)).toBe(false);
  });

  it("sends a Location guess pick as has_coords only when it decides", () => {
    expect(DIMENSIONS.locationGuess.param).toBe("has_coords");
    expect(hasCoordsFilter([])).toBeUndefined();
    expect(hasCoordsFilter(["guessed"])).toBe(true);
    expect(hasCoordsFilter(["blind"])).toBe(false);
    expect(hasCoordsFilter(["guessed", "blind"])).toBeUndefined();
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
