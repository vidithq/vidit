import { render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
let queryId: string | null = null;
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace, back: vi.fn() }),
  useParams: () => ({ username: "ana" }),
  useSearchParams: () => new URLSearchParams(queryId ? `id=${queryId}` : ""),
}));

import { recordNavigation } from "@/lib/navigation";

import DetectionReviewRedirectPage from "./page";

beforeEach(() => {
  replace.mockClear();
  queryId = null;
  window.sessionStorage.clear();
});

describe("the legacy review route", () => {
  it("redirects straight to the unified detections workspace", async () => {
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/detections"));
  });

  it("preserves ?id= when redirecting", async () => {
    queryId = "d7";
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/profile/ana/detections?id=d7"));
  });

  it("keeps itself out of the back-stack before redirecting", async () => {
    render(<DetectionReviewRedirectPage />);
    await waitFor(() => expect(replace).toHaveBeenCalled());

    recordNavigation("/profile/ana/detections/review");
    expect(window.sessionStorage.getItem("vidit:nav-stack")).toBeNull();

    recordNavigation("/profile/ana/detections");
    expect(JSON.parse(window.sessionStorage.getItem("vidit:nav-stack") ?? "[]")).toEqual([
      "/profile/ana/detections",
    ]);
  });
});
