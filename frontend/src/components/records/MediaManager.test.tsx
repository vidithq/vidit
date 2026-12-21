import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { Media } from "@/types";
import { MediaManager } from "./MediaManager";

const CLIP: Media = {
  id: "m1",
  role: "source",
  storage_url: "https://media.example/clip.mp4",
  kind: "video",
  sha256: "0".repeat(64),
  original_filename: "clip.mp4",
};

describe("MediaManager", () => {
  it("paints a paused frame in the file preview", () => {
    const { container } = render(<MediaManager file={CLIP} />);
    const clip = container.querySelector("video")!;
    Object.defineProperty(clip, "duration", { value: 5 });
    fireEvent.loadedMetadata(clip);
    expect(clip.currentTime).toBe(1);
    expect(clip.paused).toBe(true);
  });

  it("says a stored clip whose file does not load is unavailable, rather than a black box", () => {
    const { container } = render(<MediaManager file={CLIP} />);

    const video = container.querySelector("video");
    expect(video).not.toBeNull();
    fireEvent.error(video!);

    expect(screen.getByText("File unavailable")).toBeInTheDocument();
    expect(container.querySelector("video")).toBeNull();
  });

  it("creates an object URL preview for a staged File and revokes it on unmount", () => {
    const createUrl = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:staged-photo");
    const revokeUrl = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const staged = new File(["bytes"], "photo.jpg", { type: "image/jpeg" });

    const { unmount } = render(<MediaManager file={staged} />);
    const img = screen.getByAltText("photo.jpg");
    expect(img).toHaveAttribute("src", "blob:staged-photo");
    expect(createUrl).toHaveBeenCalledWith(staged);

    unmount();
    expect(revokeUrl).toHaveBeenCalledWith("blob:staged-photo");
  });
});
