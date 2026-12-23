import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetClientStores } from "./clientStorage";
import { markTourSeen, useTourSeen, type TourId } from "./tutorialPreference";

describe("tutorialPreference", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetClientStores();
  });

  it("tracks seen state per tour id and per user id", () => {
    const { result, rerender } = renderHook(
      ({ tourId, userId }: { tourId: TourId; userId: string | null }) =>
        useTourSeen(tourId, userId),
      { initialProps: { tourId: "assist" as TourId, userId: "user-1" as string | null } },
    );

    expect(result.current).toBe(false);

    act(() => {
      markTourSeen("assist", "user-1");
    });
    expect(result.current).toBe(true);

    rerender({ tourId: "submit", userId: "user-1" });
    expect(result.current).toBe(false);

    rerender({ tourId: "assist", userId: "user-2" });
    expect(result.current).toBe(false);

    rerender({ tourId: "assist", userId: null });
    expect(result.current).toBe(false);
  });
});
