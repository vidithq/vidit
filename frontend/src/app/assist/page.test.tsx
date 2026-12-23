import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api";
import { detectAssistShots } from "@/lib/assist";
import { resetClientStores } from "@/lib/clientStorage";
import { importSourceFile } from "@/lib/sources";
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
vi.mock("@/lib/assist", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/assist")>()),
  detectAssistShots: vi.fn(),
}));
vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  importSourceFile: vi.fn(),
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

describe("Assist first-run walkthrough", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetClientStores();
    navState.search = "";
  });

  it("opens automatically on a first blank visit, steps through all four steps, and links the guide icon", () => {
    render(<AssistPage />);

    expect(screen.getByRole("link", { name: "Assist guide" })).toHaveAttribute(
      "href",
      "/guide/assist",
    );
    expect(screen.getByText("Step 1 of 4")).toBeInTheDocument();
    expect(
      within(screen.getByRole("region", { name: "Assist walkthrough" })).getByRole("heading", {
        name: "Source",
      }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 2 of 4")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 3 of 4")).toBeInTheDocument();
    // Advancing to Location opens the Location card so the controls are visible.
    expect(screen.getByRole("slider", { name: "Radius" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 4 of 4")).toBeInTheDocument();
    expect(screen.getByText("Place found")).toBeInTheDocument();
    expect(screen.getByText("Search lead")).toBeInTheDocument();
    expect(screen.getByText("Unverified / Not found")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("region", { name: "Assist walkthrough" })).toBeNull();
  });

  it("opens the video shots walkthrough only when a multi-shot video finishes detection", async () => {
    vi.mocked(importSourceFile).mockResolvedValue({
      id: "vid-1",
      kind: "video",
      storage_url: "/clip.mp4",
      sha256: "abc123",
      original_filename: "clip.mp4",
      post_text: "",
      post_media: [{ kind: "video" }],
    } as never);
    vi.mocked(detectAssistShots).mockResolvedValue({
      duration_s: 24,
      shots: [
        { index: 0, start_s: 0, end_s: 10, preview_url: "/s0.jpg" },
        { index: 1, start_s: 10, end_s: 24, preview_url: "/s1.jpg" },
      ],
    } as never);

    render(<AssistPage />);
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }));
    expect(screen.queryByRole("region", { name: "Video shots walkthrough" })).toBeNull();

    fireEvent.change(screen.getByLabelText("X, Telegram, TikTok or Facebook post link"), {
      target: { value: "https://x.com/analyst/status/1234567890" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    const shotsRegion = await screen.findByRole("region", { name: "Video shots walkthrough" });
    expect(within(shotsRegion).getByRole("heading", { name: "Select shots" })).toBeInTheDocument();

    fireEvent.click(within(shotsRegion).getByRole("button", { name: "Next" }));
    expect(
      within(shotsRegion).getByRole("heading", { name: "Edit clips and capture frames" }),
    ).toBeInTheDocument();

    fireEvent.click(within(shotsRegion).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("region", { name: "Video shots walkthrough" })).toBeNull();
  });

  it("reopens when launched from the guide via ?tour=1 even after dismissal", () => {
    const { unmount } = render(<AssistPage />);
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }));
    expect(screen.queryByRole("region", { name: "Assist walkthrough" })).toBeNull();
    unmount();

    navState.search = "tour=1";
    render(<AssistPage />);
    expect(screen.getByText("Step 1 of 4")).toBeInTheDocument();
  });

  it("stays closed when retrying a previous run", async () => {
    navState.search = "from_run=previous";
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      source_kind: "upload",
      source_url: "https://example.org/source",
      source_media: [{ kind: "image", url: "/pic1.jpg" }, { kind: "image", url: "/pic2.jpg" }],
    });

    render(<AssistPage />);
    await screen.findByText("Reusing 2 media files from previous run");
    expect(screen.queryByRole("region", { name: "Assist walkthrough" })).toBeNull();
  });
});
