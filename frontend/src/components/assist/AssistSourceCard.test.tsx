import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import type { AssistShotsRead } from "@/lib/assist";
import { AssistSourceCard } from "./AssistSourceCard";
import {
  asset,
  assistInput,
  inspect,
  normalizeClipRanges,
  emptyAssistSource,
  type AssistSourceValue,
} from "./assistMedia";

const apiMocks = vi.hoisted(() => ({
  importSourceFile: vi.fn(),
  uploadVideoFrame: vi.fn(),
  detectAssistShots: vi.fn(),
}));

vi.mock("@/lib/sources", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/sources")>();
  return {
    ...actual,
    importSourceFile: apiMocks.importSourceFile,
    uploadVideoFrame: apiMocks.uploadVideoFrame,
  };
});

vi.mock("@/lib/assist", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/assist")>();
  return {
    ...actual,
    detectAssistShots: apiMocks.detectAssistShots,
  };
});

const LINK_LABEL = "X, Telegram, TikTok or Facebook post link";
const POST = "https://x.com/user/status/1";

function initialSourceValue(overrides?: Partial<AssistSourceValue>): AssistSourceValue {
  return { ...emptyAssistSource(), ...overrides };
}

function Harness({
  initial,
  onValue,
}: {
  initial?: AssistSourceValue;
  onValue?: (next: AssistSourceValue) => void;
}) {
  const [value, setValue] = useState<AssistSourceValue>(() => initial ?? initialSourceValue());
  return (
    <AssistSourceCard
      value={value}
      onChange={(next) => {
        setValue(next);
        onValue?.(next);
      }}
    />
  );
}

const THREE_SHOTS: AssistShotsRead = {
  duration_s: 14,
  shots: [
    {
      index: 1,
      start_s: 0,
      end_s: 4,
      duration_s: 4,
      thumbnail_url: "data:image/jpeg;base64,/9j/4AAQ",
    },
    {
      index: 2,
      start_s: 4,
      end_s: 9,
      duration_s: 5,
      thumbnail_url: "data:image/jpeg;base64,/9j/4AAQ",
    },
    {
      index: 3,
      start_s: 9,
      end_s: 14,
      duration_s: 5,
      thumbnail_url: "data:image/jpeg;base64,/9j/4AAQ",
    },
  ],
};

function stagedUpload(id: string, kind: "image" | "video", post: ("image" | "video")[] = []) {
  return {
    id,
    kind,
    purpose: "source" as const,
    sha256: id.padEnd(64, "0"),
    original_sha256: null,
    mime: kind === "video" ? "video/mp4" : "image/jpeg",
    original_filename: `${id}.${kind === "video" ? "mp4" : "jpg"}`,
    storage_url: `https://media.example/${id}`,
    expires_at: "2026-12-30T00:00:00Z",
    post_media: post,
    posted_at: null,
    post_text: null,
  };
}

beforeEach(() => {
  apiMocks.importSourceFile.mockReset();
  apiMocks.uploadVideoFrame.mockReset();
  apiMocks.detectAssistShots.mockReset();
});

describe("AssistSourceCard shot selection", () => {
  it("requires an explicit selection on cuts and merges consecutive shots", async () => {
    apiMocks.importSourceFile.mockResolvedValue({
      id: "upload-vid-1",
      kind: "video",
      purpose: "source",
      sha256: "a".repeat(64),
      original_sha256: null,
      mime: "video/mp4",
      original_filename: "clip.mp4",
      storage_url: "https://media.example/clip.mp4",
      expires_at: "2026-12-30T00:00:00Z",
      post_media: ["video"],
      posted_at: "2026-12-01T10:00:00Z",
      post_text: null,
    });
    apiMocks.detectAssistShots.mockResolvedValue(THREE_SHOTS);

    const latest: { current: AssistSourceValue | null } = { current: null };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );

    fireEvent.change(screen.getByLabelText(LINK_LABEL), {
      target: { value: "https://x.com/user/status/123456" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    await waitFor(() => {
      expect(apiMocks.detectAssistShots).toHaveBeenCalledWith(
        { upload_id: "upload-vid-1" },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });

    const shot1 = await screen.findByRole("button", { name: "Shot 1, 0:00 -> 0:04" });
    const shot2 = screen.getByRole("button", { name: "Shot 2, 0:04 -> 0:09" });
    const shot3 = screen.getByRole("button", { name: "Shot 3, 0:09 -> 0:14" });
    expect(shot1).toHaveAttribute("aria-pressed", "false");
    expect(inspect(latest.current!).missing).toBe("Select shots or edit clips");
    fireEvent.click(shot1);
    fireEvent.click(shot3);
    expect(assistInput(latest.current!).clip_ranges).toEqual([
      { start_s: 0, end_s: 4 },
      { start_s: 9, end_s: 14 },
    ]);
    fireEvent.click(shot2);
    expect(assistInput(latest.current!).clip_ranges).toBeNull();
    fireEvent.click(shot1);
    expect(assistInput(latest.current!).clip_ranges).toEqual([{ start_s: 4, end_s: 14 }]);
    click("Clear");
    expect(screen.getByText("0/3")).toBeInTheDocument();
    click("Select all");
    expect(screen.getByText("3/3")).toBeInTheDocument();
    expect(assistInput(latest.current!)).toMatchObject({
      upload_id: "upload-vid-1",
      clip_ranges: null,
    });
  });

  it("edits a missed cut and submits precise disjoint ranges on the original timeline", async () => {
    const initial = initialSourceValue({
      items: [asset(stagedUpload("vid", "video"), POST)],
    });
    let last = initial;
    apiMocks.detectAssistShots.mockResolvedValue({ duration_s: 12, shots: [] });
    render(
      <Harness
        initial={initial}
        onValue={(next) => {
          last = next;
        }}
      />,
    );
    await screen.findByText("No cuts detected");
    expect(assistInput(last).clip_ranges).toBeNull();
    click("Edit clips");
    const start = screen.getByLabelText("Start");
    const end = screen.getByLabelText("End");
    fireEvent.change(start, { target: { value: "0:02.125" } });
    fireEvent.change(end, { target: { value: "0:01" } });
    expect(screen.getByRole("button", { name: "Save clips" })).toBeDisabled();
    fireEvent.change(end, { target: { value: "0:05" } });
    click("Add clip");
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "8" } });
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "10.5" } });
    click("Save clips");
    expect(assistInput(last).clip_ranges).toEqual([
      { start_s: 2.125, end_s: 5 },
      { start_s: 8, end_s: 10.5 },
    ]);
    click("Use full video");
    expect(assistInput(last).clip_ranges).toBeNull();
  });

  it("shows why shot detection failed and detects again on Retry", async () => {
    apiMocks.importSourceFile.mockResolvedValue({
      id: "upload-slow-1",
      kind: "video",
      purpose: "source",
      sha256: "d".repeat(64),
      original_sha256: null,
      mime: "video/mp4",
      original_filename: "slow.mp4",
      storage_url: "https://media.example/slow.mp4",
      expires_at: "2026-12-30T00:00:00Z",
      post_media: ["video"],
      posted_at: null,
      post_text: null,
    });
    apiMocks.detectAssistShots.mockRejectedValueOnce(new Error("Shot detection timed out on this video."));
    apiMocks.detectAssistShots.mockResolvedValueOnce(THREE_SHOTS);

    const latest: { current: AssistSourceValue } = { current: initialSourceValue() };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText(LINK_LABEL), {
      target: { value: "https://x.com/user/status/777" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByText("Shot detection timed out on this video.")).toBeInTheDocument();
    expect(inspect(latest.current).video?.status === "loading").toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Retry detection" }));

    expect(await screen.findByText("0/3")).toBeInTheDocument();
    expect(apiMocks.detectAssistShots).toHaveBeenCalledTimes(2);
  });

  it("reports shots as pending until detection ends", async () => {
    let resolveShots: (value: AssistShotsRead) => void = () => {};
    apiMocks.detectAssistShots.mockReturnValueOnce(
      new Promise<AssistShotsRead>((resolve) => {
        resolveShots = resolve;
      }),
    );
    const initial = initialSourceValue({ items: [asset(stagedUpload("vid", "video"), POST)] });
    const latest = { current: initial };
    render(
      <Harness
        initial={initial}
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );

    await waitFor(() => expect(apiMocks.detectAssistShots).toHaveBeenCalledOnce());
    expect(inspect(latest.current).video?.status === "loading").toBe(true);
    expect(inspect(initialSourceValue()).video?.status === "loading").toBe(false);

    resolveShots(THREE_SHOTS);
    expect(await screen.findByText("0/3")).toBeInTheDocument();
    expect(inspect(latest.current).video?.status === "loading").toBe(false);
  });

  it("hides the shot selector when only one shot is detected or when media is an image", async () => {
    apiMocks.detectAssistShots.mockResolvedValueOnce({
      duration_s: 5,
      shots: [THREE_SHOTS.shots![0]],
    });
    apiMocks.importSourceFile.mockResolvedValueOnce({
      id: "upload-single-1",
      kind: "video",
      purpose: "source",
      sha256: "b".repeat(64),
      original_sha256: null,
      mime: "video/mp4",
      original_filename: "single.mp4",
      storage_url: "https://media.example/single.mp4",
      expires_at: "2026-12-30T00:00:00Z",
      post_media: ["video"],
      posted_at: null,
      post_text: null,
    });

    const { rerender } = render(<Harness key="vid" />);
    fireEvent.change(screen.getByLabelText(LINK_LABEL), {
      target: { value: "https://x.com/user/status/999" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    await waitFor(() => expect(apiMocks.detectAssistShots).toHaveBeenCalledOnce());
    expect(screen.queryByRole("group", { name: "Video shots" })).not.toBeInTheDocument();

    apiMocks.detectAssistShots.mockClear();
    apiMocks.importSourceFile.mockResolvedValueOnce({
      id: "upload-img-1",
      kind: "image",
      purpose: "source",
      sha256: "c".repeat(64),
      original_sha256: null,
      mime: "image/jpeg",
      original_filename: "still.jpg",
      storage_url: "https://media.example/still.jpg",
      expires_at: "2026-12-30T00:00:00Z",
      post_media: ["image"],
      posted_at: null,
      post_text: null,
    });

    rerender(<Harness key="img" />);
    fireEvent.change(screen.getByLabelText(LINK_LABEL), {
      target: { value: "https://x.com/user/status/888" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    await waitFor(() => expect(apiMocks.importSourceFile).toHaveBeenCalledTimes(2));
    // The first file's import also asks for the text of the posts the post names.
    expect(apiMocks.importSourceFile).toHaveBeenLastCalledWith("https://x.com/user/status/888", 0, true);
    expect(apiMocks.detectAssistShots).not.toHaveBeenCalled();
  });
});

describe("AssistSourceCard several media", () => {
  it("includes every photo and the selected video only", async () => {
    const post: ("image" | "video")[] = ["image", "video", "image", "video"];
    apiMocks.importSourceFile.mockImplementation((_url: string, index: number) =>
      Promise.resolve(stagedUpload(`post-${index}`, post[index], post)),
    );
    apiMocks.detectAssistShots.mockResolvedValue({ duration_s: 5, shots: [] });

    const latest: { current: AssistSourceValue | null } = { current: null };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText(LINK_LABEL), {
      target: { value: "https://x.com/user/status/42" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    const choose = await screen.findByLabelText("Video to analyze");
    await screen.findByText("No cuts detected");
    expect(assistInput(latest.current!)).toMatchObject({
      upload_id: "post-0",
      additional_upload_ids: ["post-1", "post-2"],
    });
    fireEvent.change(choose, { target: { value: "post-3" } });
    await waitFor(() => expect(apiMocks.detectAssistShots).toHaveBeenCalledTimes(2));
    expect(assistInput(latest.current!)).toMatchObject({
      upload_id: "post-0",
      additional_upload_ids: ["post-2", "post-3"],
    });
    click("Remove post-0.jpg");
    expect(assistInput(latest.current!).upload_id).toBe("post-2");
  });
});

function typeLink(value: string) {
  fireEvent.change(screen.getByLabelText(LINK_LABEL), { target: { value } });
}

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("Post links", () => {
  const telegram = "https://t.me/channel/42";
  let latest: AssistSourceValue;

  function renderCard(initial = initialSourceValue()) {
    latest = initial;
    render(
      <Harness
        initial={initial}
        onValue={(next) => {
          latest = next;
        }}
      />,
    );
  }

  beforeEach(() => {
    const scroll = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    return () => {
      HTMLElement.prototype.scrollIntoView = scroll;
    };
  });

  it.each([
    "https://example.org/clip.mp4",
    "https://bsky.app/profile/a.bsky.social/post/3k",
    "https://vidit.example/sources/550e8400-e29b-41d4-a716-446655440000",
    "https://t.me/c/123/4",
    "https://www.facebook.com/UkrainianSOF",
  ])("refuses %s", (link) => {
    renderCard();
    expect(screen.queryByLabelText("Media files")).toBeNull();
    typeLink(link);
    click("Import");
    expect(screen.getByRole("alert")).toHaveTextContent(
      "X, public Telegram, TikTok or Facebook post",
    );
    expect(apiMocks.importSourceFile).not.toHaveBeenCalled();
  });

  it("groups the files of several posts and removes a post with its files", async () => {
    apiMocks.importSourceFile.mockImplementation(async (url: string) =>
      stagedUpload(url === telegram ? "b" : "a", "image", ["image"]),
    );
    renderCard();
    typeLink(POST);
    click("Import");
    await screen.findByText("1 photo");

    click("Add source");
    typeLink(POST);
    click("Import");
    expect(screen.getByRole("alert")).toHaveTextContent("already in use");
    typeLink(telegram);
    click("Import");
    const group = await screen.findByRole("region", { name: "Source 2" });
    expect(within(group).getByRole("link")).toHaveAttribute("href", telegram);
    expect(assistInput(latest)).toMatchObject({ upload_id: "a", additional_upload_ids: ["b"] });

    click("Remove source 1");
    expect(assistInput(latest)).toMatchObject({ upload_id: "b", additional_upload_ids: [] });
    click("Remove source 1");
    expect(screen.getByLabelText(LINK_LABEL)).toHaveValue("");
    expect(inspect(latest).missing).toBe("Source media");
  });

  it("keeps the link when the import fails", async () => {
    apiMocks.importSourceFile.mockRejectedValue(new Error("The post serves no file."));
    renderCard();
    typeLink(telegram);
    click("Import");
    expect(await screen.findByRole("alert")).toHaveTextContent("The post serves no file.");
    expect(screen.getByLabelText(LINK_LABEL)).toHaveValue(telegram);
  });

  it("detects shots on a reused run video, preserves prefilled ranges, and allows Add source", async () => {
    apiMocks.detectAssistShots.mockResolvedValueOnce(THREE_SHOTS);
    apiMocks.importSourceFile.mockResolvedValueOnce(stagedUpload("extra-photo", "image", ["image"]));
    renderCard(
      initialSourceValue({
        reusedRun: {
          runId: "prev-run-1",
          label: "Previous video run",
          preview: null,
          mediaCount: 1,
          sourceUrl: POST,
          videoUrl: "https://media.example/prev.mp4",
          duration: 14,
          ranges: [[4, 9]],
          status: "loading",
          shots: [],
        },
      }),
    );

    await waitFor(() => {
      expect(apiMocks.detectAssistShots).toHaveBeenCalledWith(
        { run_id: "prev-run-1" },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });
    const shot2 = await screen.findByRole("button", { name: "Shot 2, 0:04 -> 0:09" });
    expect(shot2).toHaveAttribute("aria-pressed", "true");
    expect(assistInput(latest)).toEqual({
      upload_id: null,
      additional_upload_ids: [],
      retry_from_run_id: "prev-run-1",
      retry_media_index: null,
      clip_ranges: [{ start_s: 4, end_s: 9 }],
    });

    // Adding a second source with the same link is rejected.
    click("Add source");
    typeLink(POST);
    click("Import");
    expect(screen.getByRole("alert")).toHaveTextContent("already in use");

    // Adding a photo from another post merges it alongside the reused run.
    typeLink(telegram);
    click("Import");
    await screen.findByRole("region", { name: "Source 2" });
    expect(assistInput(latest)).toEqual({
      upload_id: null,
      additional_upload_ids: ["extra-photo"],
      retry_from_run_id: "prev-run-1",
      retry_media_index: null,
      clip_ranges: [{ start_s: 4, end_s: 9 }],
    });

    // Removing the added source keeps the reused run intact.
    click("Remove source 2");
    expect(screen.getByText("Reusing media from previous run")).toBeInTheDocument();
    expect(assistInput(latest).retry_from_run_id).toBe("prev-run-1");
    expect(assistInput(latest).additional_upload_ids).toEqual([]);
  });

  it("refuses adding a second video when the reused run already has a video", async () => {
    apiMocks.detectAssistShots.mockResolvedValueOnce({ duration_s: 10, shots: [] });
    apiMocks.importSourceFile.mockResolvedValueOnce(stagedUpload("extra-vid", "video", ["video"]));
    renderCard(
      initialSourceValue({
        reusedRun: {
          runId: "prev-run-2",
          label: "Previous video run",
          preview: null,
          mediaCount: 1,
          sourceUrl: POST,
          videoUrl: "https://media.example/prev.mp4",
          duration: 10,
          ranges: [],
          status: "loading",
          shots: [],
        },
      }),
    );

    await screen.findByText("No cuts detected");
    click("Add source");
    typeLink(telegram);
    click("Import");
    expect(await screen.findByRole("alert")).toHaveTextContent("one video at most");
  });

  it("blocks proceeding when shot detection rejects a video with HTTP 400", async () => {
    apiMocks.importSourceFile.mockResolvedValueOnce(stagedUpload("too-long-1", "video", ["video"]));
    apiMocks.detectAssistShots.mockRejectedValueOnce(
      new ApiError("video duration 720.0s exceeds maximum of 600s", 400),
    );

    const latest: { current: AssistSourceValue } = { current: initialSourceValue() };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText(LINK_LABEL), { target: { value: POST } });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "video duration 720.0s exceeds maximum of 600s",
    );
    expect(screen.queryByRole("button", { name: "Retry detection" })).toBeNull();
    expect(screen.getByRole("button", { name: "Edit clips" })).toBeDisabled();
    expect(inspect(latest.current).missing).toBe("Unsupported video");
  });

  it("blocks proceeding when a video exceeds the 10-minute limit, fails playback, or has invalid clips", async () => {
    apiMocks.importSourceFile.mockResolvedValueOnce(stagedUpload("vid-guard", "video", ["video"]));
    apiMocks.detectAssistShots.mockRejectedValueOnce(new Error("Shot detection timed out on this video."));

    const latest: { current: AssistSourceValue } = { current: initialSourceValue() };
    const { container } = render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );
    fireEvent.change(screen.getByLabelText(LINK_LABEL), { target: { value: POST } });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await screen.findByText("Shot detection timed out on this video.");

    const videoEl = container.querySelector("video")!;
    Object.defineProperty(videoEl, "duration", { configurable: true, value: 605 });
    fireEvent.loadedMetadata(videoEl);

    expect(await screen.findByRole("alert")).toHaveTextContent("at most 10 minutes long");
    expect(screen.getByRole("button", { name: "Edit clips" })).toBeDisabled();
    expect(inspect(latest.current).missing).toBe("Video too long");

    fireEvent.error(videoEl);
    await waitFor(() => {
      expect(inspect(latest.current).missing).toBe("Unplayable video");
    });

    const baseVideo = asset(stagedUpload("v-check", "video", ["video"]), POST);
    if (baseVideo.kind !== "video") throw new Error("expected video");
    // A browser playback error does not block submission when server shot detection succeeded.
    expect(
      inspect({
        link: POST,
        items: [{ ...baseVideo, status: "ready", duration: 20, ranges: [[0, 10]], unplayable: true }],
      }).missing,
    ).toBeNull();
    expect(
      inspect({
        link: POST,
        items: [{ ...baseVideo, status: "ready", duration: 20, ranges: [[1, 1.02]] }],
      }).missing,
    ).toBe("Invalid clips");
    expect(
      inspect({
        link: POST,
        items: [{ ...baseVideo, status: "ready", duration: 20, ranges: [[0, 601]] }],
      }).missing,
    ).toBe("Invalid clips");
    expect(normalizeClipRanges([[0, 457.9]], 457.921)).toEqual([]);
  });
});
