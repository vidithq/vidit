import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Dialog } from "./Dialog";

describe("Dialog", () => {
  it("renders title, body, neutral border and an icon close button focused on open", () => {
    const onClose = vi.fn();
    render(
      <Dialog title="Account details" onClose={onClose}>
        <p>Body copy</p>
      </Dialog>,
    );

    const dialog = screen.getByRole("dialog", { name: "Account details" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(screen.getByRole("heading", { level: 2, name: "Account details" })).toBeInTheDocument();
    expect(screen.getByText("Body copy")).toBeInTheDocument();

    const close = screen.getByRole("button", { name: "Close" });
    expect(close).toHaveFocus();

    const card = screen.getByText("Body copy").parentElement!;
    expect(card.className).toContain("border-neutral-700");
    expect(card.className).not.toContain("border-orange-500/40");
    expect(card.className).not.toContain("border-red-500/40");

    fireEvent.click(close);
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(dialog);
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it("supports custom accessible label, accent or danger tones, and hiding the header close button", () => {
    const onClose = vi.fn();
    render(
      <Dialog
        title="ana"
        label="ana connections"
        tone="danger"
        showClose={false}
        widthClass="w-[min(32rem,calc(100vw-3rem))]"
        onClose={onClose}
      >
        <p>Danger copy</p>
        <button type="button" data-overlay-close="" onClick={onClose}>
          Cancel
        </button>
      </Dialog>,
    );

    expect(screen.getByRole("dialog", { name: "ana connections" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();

    const card = screen.getByText("Danger copy").parentElement!;
    expect(card.className).toContain("border-red-500/40");
    expect(card.className).toContain("w-[min(32rem,calc(100vw-3rem))]");
  });
});
