import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { mediaItem } from "@/test/media";
import { MediaGallery } from "./MediaGallery";

const IMAGE = mediaItem({ id: "i" });
const VIDEO = mediaItem({ id: "v", storage_url: "/media/a.mp4", kind: "video" });

describe("MediaGallery", () => {
  it("says so when there is no media", () => {
    render(<MediaGallery media={null} alt="T" />);
    expect(screen.getByText("No file")).toBeInTheDocument();
  });

  // The tile itself opens the uncropped view.
  it("opens the viewer from an image tile", () => {
    render(<MediaGallery media={IMAGE} alt="A street corner" />);
    expect(screen.queryByRole("dialog")).toBeNull();

    // Named by its alt, so several tiles stay distinguishable.
    fireEvent.click(
      screen.getByRole("button", { name: "View image: A street corner" }),
    );
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  // A video tile is the shared player: its bar owns play, scrub, download and
  // expand (`onExpand`). The bar download shares the name, hence the count.
  it("plays a video tile in the shared player, with no floating tile controls", async () => {
    const { container } = render(<MediaGallery media={VIDEO} alt="A clip" />);

    await waitFor(() => expect(container.querySelector("media-controller")).not.toBeNull());
    expect(container.querySelector("video[controls]")).toBeNull();
    expect(screen.queryByRole("button", { name: /^View image/ })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Download" }).closest("media-control-bar"),
    ).not.toBeNull();
  });

  it("opens the viewer from a video tile's expand control", async () => {
    render(<MediaGallery media={VIDEO} alt="A clip" />);
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(await screen.findByRole("button", { name: "Expand video" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("carries a download on an image tile", () => {
    render(<MediaGallery media={IMAGE} alt="T" />);

    expect(screen.getByRole("button", { name: "Download" })).toBeInTheDocument();
  });
});
