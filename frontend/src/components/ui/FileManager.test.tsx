import { render, screen, fireEvent } from "@testing-library/react";
import Image from "next/image";
import { describe, expect, it, vi } from "vitest";

import { FileManager, type FileManagerItem } from "./FileManager";

const baseProps = {
  accept: "image/*",
  addLabel: "Add media",
};

describe("FileManager", () => {
  it("renders a non-viewable item's content directly, with no view button", () => {
    const item: FileManagerItem = {
      key: "a",
      content: <Image alt="plain" src="/a.jpg" width={100} height={100} />,
    };
    render(<FileManager {...baseProps} item={item} />);
    expect(screen.getByAltText("plain")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /view/i })).toBeNull();
  });

  it("opens the lightbox with the item's viewContent on tile click, and closes on the close button", () => {
    const item: FileManagerItem = {
      key: "a",
      content: <Image alt="thumb" src="/a-thumb.jpg" width={100} height={100} />,
      viewContent: <Image alt="enlarged" src="/a-hero.jpg" width={400} height={400} />,
      viewLabel: "View image",
    };
    render(<FileManager {...baseProps} item={item} />);

    expect(screen.queryByAltText("enlarged")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "View image" }));

    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getByAltText("enlarged")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes the lightbox on Escape", () => {
    const item: FileManagerItem = {
      key: "a",
      content: <Image alt="thumb" src="/a-thumb.jpg" width={100} height={100} />,
      viewContent: <Image alt="enlarged" src="/a-hero.jpg" width={400} height={400} />,
    };
    render(<FileManager {...baseProps} item={item} />);
    fireEvent.click(screen.getByRole("button", { name: "View" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps remove and view as unambiguous, separate clicks: removing a viewable item never opens the lightbox", () => {
    const onRemove = vi.fn();
    const item: FileManagerItem = {
      key: "a",
      content: <Image alt="thumb" src="/a-thumb.jpg" width={100} height={100} />,
      viewContent: <Image alt="enlarged" src="/a-hero.jpg" width={400} height={400} />,
      onRemove,
      removeLabel: "Remove media",
    };
    render(<FileManager {...baseProps} item={item} />);

    fireEvent.click(screen.getByRole("button", { name: "Remove media" }));
    expect(onRemove).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "View" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("covers a gated item and keeps its lightbox shut until the reader confirms", () => {
    const item: FileManagerItem = {
      key: "a",
      content: <Image alt="thumb" src="/a-thumb.jpg" width={100} height={100} />,
      viewContent: <Image alt="enlarged" src="/a-hero.jpg" width={400} height={400} />,
      viewLabel: "View image",
      gated: true,
    };
    render(<FileManager {...baseProps} item={item} />);

    const reveal = screen.getByRole("button", {
      name: "Show graphic content (18 or older)",
    });
    expect(screen.getByAltText("thumb").closest("[inert]")).not.toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(reveal);

    expect(screen.getByAltText("thumb").closest("[inert]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "View image" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});
