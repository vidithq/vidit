import { describe, expect, it, vi } from "vitest";

import { EMPTY_FILTERS, type FilterState } from "@/lib/filters";
import { activePills, dimensionOptions } from "./labels";

const NO_VOCABULARY = { tags: [], conflicts: [] };
const state = (patch: Partial<FilterState>): FilterState => ({ ...EMPTY_FILTERS, ...patch });

describe("filter labels", () => {
  it("offers the Show options each surface lists", () => {
    const values = (surface: "map" | "search" | "feed") =>
      dimensionOptions("show", surface, NO_VOCABULARY).map((o) => o.label);
    expect(values("map")).toEqual(["Draft", "Geolocated", "Sites"]);
    expect(values("feed")).toEqual(["Requested", "Draft", "Geolocated"]);
    expect(values("search")).toEqual([
      "Requested",
      "Draft",
      "Geolocated",
      "Sites",
      "Cases",
      "Sources",
      "Analysts",
      "Organizations",
    ]);
  });

  it("names every active filter as a removable pill, in panel order", () => {
    const onPatch = vi.fn();
    const pills = activePills(
      "feed",
      state({
        show: ["requested"],
        locationGuess: ["blind"],
        following: true,
        approvedBy: { kind: "organization", slug: "osw", name: "Open Source Watch" },
        eventFrom: "2024-01-01",
      }),
      NO_VOCABULARY,
      onPatch,
    );
    expect(pills.map((p) => [p.filter, p.label])).toEqual([
      ["Show", "Requested"],
      ["Event date", "From 1 Jan 2024"],
      ["Location guess", "No guess"],
      [undefined, "Following"],
      ["Approved by", "Open Source Watch"],
    ]);
    pills[0].onRemove();
    expect(onPatch).toHaveBeenLastCalledWith({ show: [] });
    pills[1].onRemove();
    expect(onPatch).toHaveBeenLastCalledWith({ eventFrom: "", eventTo: "" });
    pills[3].onRemove();
    expect(onPatch).toHaveBeenLastCalledWith({ following: false });
  });
});
