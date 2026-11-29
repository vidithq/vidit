import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { replace } from "@/test/navigationStub";

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { useRequireAuth } from "./useRequireAuth";

describe("useRequireAuth", () => {
  beforeEach(() => {
    window.history.replaceState(null, "", "/sites/s1/sources/new?from=map");
  });

  it("sends a signed-out visitor to sign-in, which returns to this page", () => {
    renderHook(() => useRequireAuth());
    expect(replace).toHaveBeenCalledWith(
      "/login?next=%2Fsites%2Fs1%2Fsources%2Fnew%3Ffrom%3Dmap",
    );
  });

  it("waits for the session check and leaves a signed-in reader in place", () => {
    authState.loading = true;
    const { rerender } = renderHook(() => useRequireAuth());
    authState.loading = false;
    authState.user = userRow({ id: "u1" });
    rerender();
    expect(replace).not.toHaveBeenCalled();
  });
});
