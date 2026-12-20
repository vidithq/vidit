import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AssistShotsRead } from "@/lib/assist";
import type { SourceDetail } from "@/lib/sources";
import {
  AssistSourceCard,
  assistLinkIsOrigin,
  assistShotsPending,
  assistSourceKind,
  emptyAssistSource,
  type AssistSourceValue,
} from "./AssistSourceCard";

const apiMocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  importSourceFile: vi.fn(),
  uploadSourceFile: vi.fn(),
  detectAssistShots: vi.fn(),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, apiFetch: apiMocks.apiFetch };
});

vi.mock("@/lib/sources", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/sources")>();
  return {
    ...actual,
    importSourceFile: apiMocks.importSourceFile,
    uploadSourceFile: apiMocks.uploadSourceFile,
  };
});

vi.mock("@/lib/assist", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/assist")>();
  return {
    ...actual,
    detectAssistShots: apiMocks.detectAssistShots,
  };
});

const LINK_LABEL = "Post or Vidit source link";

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
  apiMocks.apiFetch.mockReset();
  apiMocks.importSourceFile.mockReset();
  apiMocks.uploadSourceFile.mockReset();
  apiMocks.detectAssistShots.mockReset();
});

describe("AssistSourceCard shot selection", () => {
  it("detects shots on video import, toggles selection with min-1 guard, and supports All", async () => {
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
    fireEvent.click(screen.getByRole("button", { name: "Fetch media" }));

    await waitFor(() => {
      expect(apiMocks.detectAssistShots).toHaveBeenCalledWith(
        { upload_id: "upload-vid-1" },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });

    const shot1 = await screen.findByRole("button", { name: "Shot 1, 0:00 -> 0:04" });
    const shot2 = screen.getByRole("button", { name: "Shot 2, 0:04 -> 0:09" });
    const shot3 = screen.getByRole("button", { name: "Shot 3, 0:09 -> 0:14" });
    expect(shot1).toHaveAttribute("aria-pressed", "true");
    expect(shot2).toHaveAttribute("aria-pressed", "true");
    expect(shot3).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("3/3")).toBeInTheDocument();

    const allButton = screen.getByRole("button", { name: "All" });
    expect(allButton).toBeDisabled();

    // Deselect shot 2 and shot 3.
    fireEvent.click(shot2);
    expect(shot2).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText("2/3")).toBeInTheDocument();
    expect(allButton).toBeEnabled();

    fireEvent.click(shot3);
    expect(shot3).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText("1/3")).toBeInTheDocument();

    // Attempting to deselect the sole remaining shot keeps it checked and surfaces a guard message.
    fireEvent.click(shot1);
    expect(shot1).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Keep at least one shot selected.")).toBeInTheDocument();
    expect(latest.current?.shotSelection?.selectedIndices).toEqual([1]);

    // Clicking All restores all shots cleanly.
    fireEvent.click(allButton);
    expect(shot2).toHaveAttribute("aria-pressed", "true");
    expect(shot3).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("3/3")).toBeInTheDocument();
    expect(latest.current?.shotSelection?.selectedIndices).toEqual([1, 2, 3]);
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
    apiMocks.detectAssistShots.mockRejectedValueOnce(
      new Error("Shot detection timed out on this video."),
    );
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
    fireEvent.click(screen.getByRole("button", { name: "Fetch media" }));

    expect(
      await screen.findByText(
        "Shot detection timed out on this video. The full video will be analyzed.",
      ),
    ).toBeInTheDocument();
    expect(assistShotsPending(latest.current)).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("3/3")).toBeInTheDocument();
    expect(apiMocks.detectAssistShots).toHaveBeenCalledTimes(2);
  });

  it("reports shots as pending until detection ends", async () => {
    let resolveShots: (value: AssistShotsRead) => void = () => {};
    apiMocks.detectAssistShots.mockReturnValueOnce(
      new Promise<AssistShotsRead>((resolve) => {
        resolveShots = resolve;
      }),
    );
    const initial = initialSourceValue({ media: [{ upload: stagedUpload("vid", "video") }] });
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
    expect(assistShotsPending(latest.current)).toBe(true);
    expect(assistShotsPending(initialSourceValue())).toBe(false);

    resolveShots(THREE_SHOTS);
    expect(await screen.findByText("3/3")).toBeInTheDocument();
    expect(assistShotsPending(latest.current)).toBe(false);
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
    fireEvent.click(screen.getByRole("button", { name: "Fetch media" }));

    await waitFor(() => expect(apiMocks.detectAssistShots).toHaveBeenCalledOnce());
    expect(screen.queryByText("Shots")).not.toBeInTheDocument();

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
    fireEvent.click(screen.getByRole("button", { name: "Fetch media" }));

    await waitFor(() => expect(apiMocks.importSourceFile).toHaveBeenCalledTimes(2));
    // The first file's import also asks for the text of the posts the post names.
    expect(apiMocks.importSourceFile).toHaveBeenLastCalledWith(
      "https://x.com/user/status/888",
      0,
      true,
    );
    expect(apiMocks.detectAssistShots).not.toHaveBeenCalled();
  });

  it("detects shots when looking up an existing Vidit video source", async () => {
    const srcId = "550e8400-e29b-41d4-a716-446655440000";
    const sourceDetail = {
      id: srcId,
      title: "Bridge drone footage",
      links: [{ url: "https://x.com/user/status/777", posted_at: null, posted_at_precision: "instant", archived: null }],
      media: {
        id: "m1",
        role: "source",
        kind: "video",
        storage_url: "https://media.example/src.mp4",
        original_filename: "src.mp4",
        sha256: "d".repeat(64),
      },
      tags: [],
      role: null,
      capture_device: "drone",
      captured_at: null,
      capture_position: null,
      is_graphic: false,
      warnings: [],
      version_no: 1,
      is_draft: false,
      head_id: null,
      current_version_no: null,
      owner: { id: "u1", username: "analyst", avatar_url: null },
      citing_events: [],
    } as unknown as SourceDetail;

    apiMocks.apiFetch.mockResolvedValue(sourceDetail);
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
      target: { value: srcId },
    });
    fireEvent.click(screen.getByRole("button", { name: "Look up" }));

    await waitFor(() => {
      expect(apiMocks.detectAssistShots).toHaveBeenCalledWith(
        { source_id: srcId },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
    });
    expect(await screen.findByRole("button", { name: "Shot 2, 0:04 -> 0:09" })).toBeInTheDocument();
    expect(assistSourceKind(latest.current!)).toBe("source");
    expect(screen.queryByLabelText(/Choose a photo or video/)).not.toBeInTheDocument();
  });
});

describe("AssistSourceCard several media", () => {
  it("stages every image and the first video of a post, and swaps the video with Next", async () => {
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
    fireEvent.click(screen.getByRole("button", { name: "Fetch media" }));

    expect(await screen.findByText("post-2.jpg")).toBeInTheDocument();
    expect(latest.current?.media.map((entry) => entry.upload.id)).toEqual([
      "post-0",
      "post-1",
      "post-2",
    ]);
    expect(screen.getByText("Video 1 of 2")).toBeInTheDocument();
    expect(assistSourceKind(latest.current!)).toBe("link");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Video 2 of 2")).toBeInTheDocument();
    expect(latest.current?.media.map((entry) => entry.upload.id)).toEqual([
      "post-0",
      "post-3",
      "post-2",
    ]);

    fireEvent.click(screen.getByRole("button", { name: "Remove post-0.jpg" }));
    expect(screen.queryByText("post-0.jpg")).not.toBeInTheDocument();
  });

  it("adds uploaded files to the list and refuses a second video", async () => {
    apiMocks.detectAssistShots.mockResolvedValue({ duration_s: 5, shots: [] });
    const latest: { current: AssistSourceValue | null } = { current: null };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );

    apiMocks.uploadSourceFile.mockResolvedValueOnce([stagedUpload("clip", "video")]);
    fireEvent.change(screen.getByLabelText(/Choose a photo or video/), {
      target: { files: [new File(["v"], "clip.mp4", { type: "video/mp4" })] },
    });
    expect(await screen.findByText("clip.mp4")).toBeInTheDocument();

    apiMocks.uploadSourceFile.mockResolvedValueOnce([stagedUpload("roof", "image")]);
    fireEvent.change(screen.getByLabelText(/Add a photo or video of the same place/), {
      target: { files: [new File(["i"], "roof.jpg", { type: "image/jpeg" })] },
    });
    expect(await screen.findByText("roof.jpg")).toBeInTheDocument();
    expect(latest.current?.media.map((entry) => entry.upload.id)).toEqual([
      "clip",
      "roof",
    ]);

    fireEvent.change(screen.getByLabelText(/Add a photo or video of the same place/), {
      target: { files: [new File(["v"], "other.mp4", { type: "video/mp4" })] },
    });
    expect(await screen.findByText(/A run takes one video at most/)).toBeInTheDocument();
    expect(apiMocks.uploadSourceFile).toHaveBeenCalledTimes(2);
  });

  it("keeps the link as the origin of added files instead of fetching it", async () => {
    apiMocks.uploadSourceFile.mockResolvedValueOnce([stagedUpload("roof", "image")]);
    const latest: { current: AssistSourceValue } = { current: initialSourceValue() };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );

    fireEvent.change(screen.getByLabelText(/Choose a photo or video/), {
      target: { files: [new File(["i"], "roof.jpg", { type: "image/jpeg" })] },
    });
    expect(await screen.findByText("roof.jpg")).toBeInTheDocument();
    expect(assistSourceKind(latest.current)).toBe("upload");
    expect(assistLinkIsOrigin(latest.current)).toBe(true);
    expect(screen.queryByRole("button", { name: "Fetch media" })).not.toBeInTheDocument();

    const origin = screen.getByLabelText(/Source link/);
    fireEvent.change(origin, { target: { value: "https://x.com/user/status/42" } });
    fireEvent.keyDown(origin, { key: "Enter" });
    expect(apiMocks.importSourceFile).not.toHaveBeenCalled();
    expect(latest.current.media.map((entry) => entry.upload.id)).toEqual(["roof"]);
    expect(latest.current.link).toBe("https://x.com/user/status/42");

    fireEvent.change(origin, { target: { value: "not a link" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a valid http:// or https:// URL");
  });

  it("drops fetched media when the link changes, and points a plain page to the file box", async () => {
    apiMocks.importSourceFile.mockResolvedValue(stagedUpload("post-0", "image", ["image"]));
    const latest: { current: AssistSourceValue } = { current: initialSourceValue() };
    render(
      <Harness
        onValue={(v) => {
          latest.current = v;
        }}
      />,
    );

    const link = screen.getByLabelText(LINK_LABEL);
    fireEvent.change(link, { target: { value: "https://x.com/user/status/42" } });
    fireEvent.keyDown(link, { key: "Enter" });
    expect(await screen.findByText("post-0.jpg")).toBeInTheDocument();

    fireEvent.change(link, { target: { value: "https://example.org/report" } });
    expect(screen.queryByText("post-0.jpg")).not.toBeInTheDocument();
    expect(latest.current.media).toEqual([]);
    expect(screen.getByRole("button", { name: "Fetch media" })).toBeDisabled();
    expect(
      screen.getByText("Nothing to fetch from this page. Add the photo or video below."),
    ).toBeInTheDocument();
  });
});
