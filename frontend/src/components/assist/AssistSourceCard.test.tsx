import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AssistShotsRead } from "@/lib/assist";
import type { SourceDetail } from "@/lib/sources";
import { AssistSourceCard } from "./AssistSourceCard";
import { asset, assistInput, inspect, emptyAssistSource, type AssistSourceValue } from "./assistMedia";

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
      source_kind: "link",
      clip_ranges: null,
      source_posted_at: "2026-12-01T10:00:00Z",
    });
  });

  it("edits a missed cut and submits precise disjoint ranges on the original timeline", async () => {
    const initial = initialSourceValue({
      link: "https://example.org/post",
      items: [asset(stagedUpload("vid", "video"))],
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
    const initial = initialSourceValue({ items: [asset(stagedUpload("vid", "video"))] });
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

  it("detects shots when looking up an existing Vidit video source", async () => {
    const srcId = "550e8400-e29b-41d4-a716-446655440000";
    const sourceDetail = {
      id: srcId,
      title: "Bridge drone footage",
      links: [
        {
          url: "https://x.com/user/status/777",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
      ],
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
    expect(assistInput(latest.current!).source_kind).toBe("source");
    expect(screen.queryByLabelText(/Choose a photo or video/)).not.toBeInTheDocument();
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

const first = "https://example.org/post";
const second = "https://example.net/post";
function typeLink(value: string) {
  fireEvent.change(screen.getByLabelText("Post or Vidit source link"), { target: { value } });
}

function upload(...names: string[]) {
  const files = names.map((name) => new File(["image"], name, { type: "image/jpeg" }));
  fireEvent.change(screen.getByLabelText("Media files"), { target: { files } });
}

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("Upload files", () => {
  let latest: AssistSourceValue;
  beforeEach(() => {
    const scroll = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = vi.fn();
    apiMocks.uploadSourceFile.mockImplementation(async (file: File) => [
      stagedUpload(file.name.split(".")[0], file.type.startsWith("video") ? "video" : "image"),
    ]);
    render(
      <Harness
        onValue={(next) => {
          latest = next;
        }}
      />,
    );
    return () => {
      HTMLElement.prototype.scrollIntoView = scroll;
    };
  });
  it("keeps the upload block when a link is entered and attaches a batch to it", async () => {
    const picker = screen.getByRole("button", { name: "Upload files" });
    typeLink(first);
    expect(screen.getByRole("button", { name: "Upload files" })).toBe(picker);
    upload("a.jpg", "b.jpg");
    expect(screen.getByLabelText("Source link")).toHaveValue(first);
    click("Add 2 files");
    expect(await screen.findByRole("link", { name: "example.org" })).toHaveAttribute("href", first);
    click("Remove a.jpg");
    expect(screen.getByText("1 photo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    expect(assistInput(latest)).toMatchObject({ source_kind: "upload", upload_id: "b", source_url: first });
  });

  it("preselects the typed source in Add media, whether it exists or is new", async () => {
    typeLink(first);
    upload("a.jpg");
    click("Add file");
    await screen.findByText("1 photo");
    click("Add media");
    const picker = screen.getByRole("button", { name: "Upload files" });
    typeLink(second);
    expect(screen.getByRole("button", { name: "Upload files" })).toBe(picker);
    upload("b.jpg");
    expect(screen.getByRole("button", { name: "New source" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("Source link")).toHaveValue(second);
    click("Add file");
    const group = await screen.findByRole("region", { name: "Source 2" });
    click("Add media");
    typeLink(second);
    upload("c.jpg");
    expect(screen.getByLabelText("Choose source")).toHaveValue(second);
    click("Add file");
    expect(await within(group).findByText("2 photos")).toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(2);
    expect(assistInput(latest)).toMatchObject({
      source_url: first,
      additional_upload_urls: { b: second, c: second },
    });
  });

  it("retains a failed post URL for a direct upload", async () => {
    const url = "https://x.com/user/status/123";
    apiMocks.importSourceFile.mockRejectedValue(new Error("Post unavailable"));
    typeLink(url);
    click("Import");
    await screen.findByRole("alert");
    upload("crop.jpg");
    expect(screen.getByLabelText("Source link")).toHaveValue(url);
    click("Add file");
    await screen.findByText("1 photo");
    expect(assistInput(latest)).toMatchObject({ source_kind: "upload", source_url: url });
  });

  it("lets a file arrive before its source link", async () => {
    upload("a.jpg");
    click("Add file");
    await screen.findByText("1 photo");
    click("Add source link");
    fireEvent.change(screen.getByLabelText("Source link"), { target: { value: "bad" } });
    click("Save link");
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a valid");
    fireEvent.change(screen.getByLabelText("Source link"), { target: { value: first } });
    click("Save link");
    expect(screen.getByRole("link", { name: "example.org" })).toHaveAttribute("href", first);
    expect(screen.getByText("1 photo")).toBeInTheDocument();
    expect(apiMocks.importSourceFile).not.toHaveBeenCalled();
  });
});
