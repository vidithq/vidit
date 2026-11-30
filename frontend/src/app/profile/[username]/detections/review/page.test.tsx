import { render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { navState, replace } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { recordNavigation } from "@/lib/navigation";

import DetectionReviewRedirectPage from "./page";

beforeEach(() => {
  navState.params = { username: "ana" };
});

describe("the legacy review route", () => {
  it("redirects straight to the unified drafts workspace", async () => {
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/drafts"));
  });

  it("preserves ?id= when redirecting", async () => {
    navState.search = "id=d7";
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/drafts?id=d7"));
  });

  it("keeps itself out of the back-stack before redirecting", async () => {
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalled());

    recordNavigation("/profile/ana/detections/review");
    expect(window.sessionStorage.getItem("vidit:nav-stack")).toBeNull();

    recordNavigation("/profile/ana/drafts");
    expect(JSON.parse(window.sessionStorage.getItem("vidit:nav-stack") ?? "[]")).toEqual([
      "/profile/ana/drafts",
    ]);
  });
});
