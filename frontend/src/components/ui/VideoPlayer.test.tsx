import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { mediaItem } from "@/test/media";
import { VideoPlayer } from "./VideoPlayer";

const VIDEO = mediaItem({
  id: "v1",
  storage_url: "/media/clip.mp4",
  kind: "video",
  original_filename: "dashcam-original.mp4",
});

// media-chrome's elements register on import, but jsdom runs no layout and
// decodes no media. These assert the surface contract: a native video with the
// app's playback settings, the intended controls, and the context's big-view
// control.
describe("VideoPlayer", () => {
  it("mounts a controller around a named native video", async () => {
    const { container } = render(
      <VideoPlayer src={VIDEO.storage_url} source={VIDEO} title="A dashcam clip" />,
    );

    const controller = await waitFor(() => {
      const el = container.querySelector("media-controller");
      expect(el).not.toBeNull();
      return el!;
    });
    // Autohide delay (kept on the element, not reflected to an attribute).
    expect((controller as unknown as { autohide: string }).autohide).toBe("2");

    const video = container.querySelector("video");
    expect(video).toHaveAttribute("slot", "media");
    expect(video).toHaveAccessibleName("A dashcam clip");
    expect(video).toHaveAttribute("playsinline");
    expect(video).toHaveAttribute("preload", "metadata");
    expect(video).not.toHaveAttribute("controls");
    expect(video).toHaveAttribute("src", "/media/clip.mp4#t=0.1");
  });

  // The bar is stripped: no casting, PiP, playback speed or captions.
  it("carries exactly play, scrub, time, volume, download and one big-view control", async () => {
    const { container } = render(<VideoPlayer src={VIDEO.storage_url} source={VIDEO} />);

    const bar = await waitFor(() => {
      const el = container.querySelector("media-control-bar");
      expect(el).not.toBeNull();
      return el!;
    });
    expect([...bar.children].map((el) => el.localName)).toEqual([
      "media-play-button",
      "media-time-range",
      "media-time-display",
      "media-mute-button",
      "media-volume-range",
      "button",
      "media-fullscreen-button",
    ]);
    expect(screen.getByRole("button", { name: "Download" })).toBeInTheDocument();
  });

  it("swaps fullscreen for an expand control when the context can enlarge", async () => {
    const onExpand = vi.fn();
    const { container } = render(
      <VideoPlayer src={VIDEO.storage_url} source={VIDEO} onExpand={onExpand} />,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Expand video" }));
    expect(container.querySelector("media-fullscreen-button")).toBeNull();
    expect(onExpand).toHaveBeenCalledTimes(1);
  });

  it("says so when the clip fails to load, keeping the original saveable", async () => {
    const { container } = render(
      <VideoPlayer
        src="/media/broken.mp4"
        source={VIDEO}
        compact
      />,
    );

    const video = await waitFor(() => {
      const el = container.querySelector("video");
      expect(el).not.toBeNull();
      return el!;
    });
    fireEvent.error(video);
    expect(screen.getByText("File unavailable")).toBeInTheDocument();
    expect(container.querySelector("media-controller")).toBeNull();
    // The download stays: the bar that carried it is gone.
    expect(screen.getByRole("button", { name: "Download" })).toBeInTheDocument();
  });

  // The verdict is keyed on the URL: the lightbox reuses one player across
  // sources.
  it("gives a new src a fresh verdict after a failure", async () => {
    const { container, rerender } = render(
      <VideoPlayer src="/media/broken.mp4" source={VIDEO} />,
    );

    const video = await waitFor(() => {
      const el = container.querySelector("video");
      expect(el).not.toBeNull();
      return el!;
    });
    fireEvent.error(video);
    expect(screen.getByText("File unavailable")).toBeInTheDocument();

    rerender(<VideoPlayer src="/media/good.mp4" source={VIDEO} />);
    expect(screen.queryByText("File unavailable")).toBeNull();
    expect(container.querySelector("media-controller")).not.toBeNull();
  });
});
