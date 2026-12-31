import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api";
import { createAssistRun, detectAssistShots } from "@/lib/assist";
import { resetClientStores } from "@/lib/clientStorage";
import { setHelpHidden } from "@/lib/helpPreference";
import { importSourceFile } from "@/lib/sources";
import { signedInAs } from "@/test/auth";
import { navState } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/components/map/ZoneDrawMap", () => import("@/test/zoneDrawMapStub"));
vi.mock("@/components/ui/VideoPlayer", () => ({
  VideoPlayer: ({ src }: { src: string }) => <video src={src} />,
}));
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
  createAssistRun: vi.fn(),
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
    vi.mocked(detectAssistShots).mockReset();
    vi.mocked(detectAssistShots).mockResolvedValue({ duration_s: 30, shots: [] });
    vi.mocked(importSourceFile).mockReset();
    const scroll = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    return () => {
      HTMLElement.prototype.scrollIntoView = scroll;
    };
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
    await waitFor(() =>
      expect(container.querySelector("video")).toHaveAttribute("src", "/first.mp4#t=0.001"),
    );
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

  it("preserves clip_ranges from the URL and disables Start until an input changes", async () => {
    navState.search = "from_run=previous&clip_start=21&clip_end=24.8";
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      status: "succeeded",
      outcome: "area",
      source_kind: "link",
      source_url: "https://example.org/source",
      source_media: [{ kind: "video", url: "/first.mp4" }],
      context: "Original context.",
      result_summary: {
        text: "Narrowed to a trench belt.",
        next_check: "Check May 2026 imagery.",
        area: { lat: 47.544, lng: 34.6375, radius_m: 90 },
        analyzed_clip: { start_s: 21, end_s: 24.8 },
      },
    });

    render(<AssistPage />);
    await screen.findByText(/1 clip/);
    expect(screen.getByDisplayValue("Original context.")).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /Include previous search summary/i })).toBeNull();
    expect(screen.queryByRole("status", { name: /Change the clip/ })).toBeNull();

    const startBtn = screen.getByRole("button", { name: "Start geolocation" });
    expect(startBtn).toBeDisabled();
    expect(startBtn).toHaveAccessibleDescription(/Change clip, source, context, or location/);

    fireEvent.change(screen.getByLabelText("Context notes"), {
      target: { value: "Original context. Looking north." },
    });
    expect(startBtn).toBeEnabled();
  });

  it("respects explicit mode=prove target and clear_area=1 on from_run", async () => {
    navState.search = "from_run=previous&mode=prove&lat=47.5441&lng=34.6372";
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      outcome: "area",
      source_kind: "link",
      source_url: "https://example.org/source",
      result_summary: { area: { lat: 47.544, lng: 34.6375, radius_m: 90 } },
    });

    render(<AssistPage />);
    await screen.findByText("Reusing media from previous run");
    expect(screen.getByRole("button", { name: "Build proof" })).toBeInTheDocument();
    expect(screen.getByDisplayValue("47.544100")).toBeInTheDocument();
    expect(screen.getByDisplayValue("34.637200")).toBeInTheDocument();
  });

  it("keeps Start disabled after 0-shot detection on full video and unlocks when adding a source", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      status: "succeeded",
      outcome: "area",
      source_kind: "link",
      source_url: "https://x.com/user/status/1",
      source_media: [{ kind: "video", url: "/first.mp4" }],
      context: "Original context.",
      result_summary: {
        text: "Narrowed to a field.",
        area: { lat: 47.544, lng: 34.6375, radius_m: 500 },
      },
    });
    vi.mocked(importSourceFile).mockResolvedValueOnce({
      id: "added-photo-1",
      kind: "image",
      purpose: "source",
      sha256: "f".repeat(64),
      original_sha256: null,
      mime: "image/jpeg",
      original_filename: "angle2.jpg",
      storage_url: "https://media.example/angle2.jpg",
      expires_at: "2026-12-30T00:00:00Z",
      post_media: ["image"],
      posted_at: null,
      post_text: null,
    });

    render(<AssistPage />);
    await screen.findByText("No cuts detected");
    const startBtn = screen.getByRole("button", { name: "Start geolocation" });
    expect(startBtn).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Add source" }));
    fireEvent.change(screen.getByLabelText("X, Telegram, TikTok or Facebook post link"), {
      target: { value: "https://t.me/channel/42" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    await screen.findByRole("region", { name: "Source 2" });
    await waitFor(() => expect(startBtn).toBeEnabled());
  });

  it("prefills media_index and clip range from a multiple_locations run without blocking Start", async () => {
    navState.search = "mode=geolocate&from_run=previous&media_index=1&clip_start=2&clip_end=9.5";
    vi.mocked(apiFetch).mockResolvedValue({
      id: "previous",
      mode: "geolocate",
      status: "succeeded",
      outcome: "multiple_locations",
      source_kind: "link",
      source_url: "https://x.com/user/status/99",
      source_media: [
        { kind: "image", url: "/first.jpg" },
        { kind: "video", url: "/second.mp4" },
      ],
      context: "Two scenes posted together.",
      result_summary: {
        text: "Two unrelated scenes detected.",
      },
    });
    vi.mocked(detectAssistShots).mockResolvedValueOnce({
      duration_s: 20,
      shots: [
        { index: 1, start_s: 0, end_s: 10, duration_s: 10, thumbnail_url: "/s1.jpg" },
        { index: 2, start_s: 10, end_s: 20, duration_s: 10, thumbnail_url: "/s2.jpg" },
      ],
    });
    vi.mocked(createAssistRun).mockResolvedValueOnce({
      run: { id: "new-run", status: "queued" },
      reused: false,
    } as never);

    render(<AssistPage />);
    const startBtn = await screen.findByRole("button", { name: "Start geolocation" });
    await waitFor(() => expect(startBtn).toBeEnabled());
    fireEvent.click(startBtn);
    const dialog = await screen.findByRole("dialog");
    const confirmBtn = within(dialog).getByRole("button", { name: /Start|Confirm/i });
    fireEvent.click(confirmBtn);
    await waitFor(() => expect(createAssistRun).toHaveBeenCalledTimes(1));
    expect(createAssistRun).toHaveBeenCalledWith(
      expect.objectContaining({
        mode: "geolocate",
        retry_from_run_id: "previous",
        retry_media_index: 1,
        clip_ranges: [{ start_s: 2, end_s: 9.5 }],
      }),
    );
  });

  it("blocks starting a run when latitude exceeds the 85-degree limit", async () => {
    navState.search = "mode=prove&lat=87.5&lng=12.0";
    render(<AssistPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Latitude must be between -85° and 85°.");
    expect(screen.getByRole("button", { name: "Build proof" })).toBeDisabled();
  });
});

describe("Assist walkthroughs", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetClientStores();
    navState.search = "";
  });

  it("stays closed on a blank visit and links the Assist guide", () => {
    render(<AssistPage />);

    expect(screen.getByRole("link", { name: "Assist guide" })).toHaveAttribute(
      "href",
      "/guide/assist",
    );
    expect(screen.queryByRole("region", { name: "Assist walkthrough" })).toBeNull();
  });

  it("opens on ?tour=1, steps through all four steps, and can be reopened", () => {
    navState.search = "tour=1";
    const { unmount } = render(<AssistPage />);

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
    expect(screen.getByRole("slider", { name: "Radius" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 4 of 4")).toBeInTheDocument();
    expect(screen.getByText("Place found")).toBeInTheDocument();
    expect(screen.getByText("Search lead")).toBeInTheDocument();
    expect(screen.getByText("Not found / No match")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("region", { name: "Assist walkthrough" })).toBeNull();
    unmount();

    // Launching from the guide again reopens even after dismissal.
    navState.search = "tour=1";
    render(<AssistPage />);
    expect(screen.getByText("Step 1 of 4")).toBeInTheDocument();
  });

  it("opens the video shots walkthrough automatically when a multi-shot video finishes detection", async () => {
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

  it("respects the help-hidden preference for the video shots walkthrough", async () => {
    setHelpHidden(true);
    vi.mocked(importSourceFile).mockResolvedValue({
      id: "vid-2",
      kind: "video",
      storage_url: "/clip2.mp4",
      sha256: "def456",
      original_filename: "clip2.mp4",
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
    fireEvent.change(screen.getByLabelText("X, Telegram, TikTok or Facebook post link"), {
      target: { value: "https://x.com/analyst/status/1234567891" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    await waitFor(() => expect(detectAssistShots).toHaveBeenCalled());
    expect(screen.queryByRole("region", { name: "Video shots walkthrough" })).toBeNull();
  });
});
