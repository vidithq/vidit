import { render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { navState, replace } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { recordNavigation } from "@/lib/navigation";

import LegacyDetectionsPage from "./page";

beforeEach(() => {
  navState.params = { username: "ana" };
});

describe("the legacy detections route", () => {
  it("redirects straight to /profile/[username]/drafts", async () => {
    render(<LegacyDetectionsPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/drafts"));
  });

  it("preserves ?id= and omits itself from the back-stack", async () => {
    navState.search = "id=d4";
    render(<LegacyDetectionsPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/drafts?id=d4"));

    recordNavigation("/profile/ana/detections");
    expect(window.sessionStorage.getItem("vidit:nav-stack")).toBeNull();
  });
});
