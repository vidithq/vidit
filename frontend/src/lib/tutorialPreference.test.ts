import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { resetClientStores } from "./clientStorage";
import { markAssistTourSeen, useAssistTourSeen } from "./tutorialPreference";

describe("tutorialPreference", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetClientStores();
  });

  it("tracks seen state per user id", () => {
    const { result, rerender } = renderHook(
      ({ userId }: { userId: string | null }) => useAssistTourSeen(userId),
      { initialProps: { userId: "user-1" as string | null } },
    );

    expect(result.current).toBe(false);

    act(() => {
      markAssistTourSeen("user-1");
    });
    expect(result.current).toBe(true);

    rerender({ userId: "user-2" });
    expect(result.current).toBe(false);

    rerender({ userId: null });
    expect(result.current).toBe(false);
  });
});
