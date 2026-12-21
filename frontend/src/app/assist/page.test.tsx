import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api";
import { signedInAs } from "@/test/auth";
import { navState } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/components/map/ZoneDrawMap", () => import("@/test/zoneDrawMapStub"));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => signedInAs("ana") }));
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => ({ enabled: true, refresh: vi.fn() }),
}));
vi.mock("@/hooks/useApiResource", () => ({ useApiResource: () => ({ data: [] }) }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch: vi.fn(),
}));

import AssistPage from "./page";

describe("Assist retry", () => {
  beforeEach(() => {
    navState.search = "from_run=previous";
  });

  it("previews the previous run's first clip when reusing its media", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      source_kind: "upload",
      source_url: "https://example.org/source",
      source_media: [{ kind: "video", url: "/first.mp4" }, { kind: "image", url: "/later.jpg" }],
      thumbnail_url: "/later-thumb.jpg",
      proof_image_url: "/proof.jpg",
    });

    const { container } = render(<AssistPage />);
    await screen.findByText("Reusing 2 media files from previous run");
    expect(container.querySelector("video")).toHaveAttribute("src", "/first.mp4#t=0.1");
  });

  it.each([100, 650, 73_000])("keeps the suggested %i m circle in the editor", async (radius) => {
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      outcome: "area",
      source_kind: "upload",
      source_url: "https://example.org/source",
      search_area: { kind: "circle", lat: 48, lng: -4, radius_m: 2500 },
      result_summary: { area: { lat: 48.01, lng: -4, radius_m: radius } },
    });

    render(<AssistPage />);
    const slider = await screen.findByRole("slider", { name: "Radius" });
    await waitFor(() => expect(slider).toHaveValue(String(radius)));
    expect(screen.getByDisplayValue("48.010000")).toBeInTheDocument();
    expect(slider).toBeValid();
  });
});
