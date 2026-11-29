import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Overlay } from "./Overlay";

describe("Overlay", () => {
  it("leaves Escape to a control inside that takes it", () => {
    const onClose = vi.fn();
    render(
      <Overlay variant="dialog" label="Filters" onClose={onClose}>
        <input
          aria-label="Field"
          onKeyDown={(e) => {
            if (e.key === "Escape") e.preventDefault();
          }}
        />
      </Overlay>,
    );

    fireEvent.keyDown(screen.getByLabelText("Field"), { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });

  it("falls back to focusing the dialog container when no close target is marked", () => {
    render(
      <Overlay variant="dialog" label="Notice" onClose={vi.fn()}>
        <button type="button">First</button>
        <button type="button">Last</button>
      </Overlay>,
    );

    const dialog = screen.getByRole("dialog", { name: "Notice" });
    expect(document.activeElement).toBe(dialog);

    // Forward Tab from the dialog container enters on the first focusable control.
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "First" }));
  });

  it("traps forward and backward Tab within focusable controls and pulls outside focus back in", () => {
    render(
      <>
        <button type="button">Outside</button>
        <Overlay variant="dialog" label="Trap" onClose={vi.fn()}>
          <button type="button" data-overlay-close="">
            First
          </button>
          <button type="button">Last</button>
        </Overlay>
      </>,
    );

    const first = screen.getByRole("button", { name: "First" });
    const last = screen.getByRole("button", { name: "Last" });
    const outside = screen.getByRole("button", { name: "Outside" });
    expect(document.activeElement).toBe(first);

    // Shift+Tab from first wraps to last.
    fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);

    // Forward Tab from last wraps to first.
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(first);

    // Forward Tab while focus escaped outside moves back into first.
    outside.focus();
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(first);

    // Shift+Tab while focus escaped outside moves back into last.
    outside.focus();
    fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);
  });

  it("keeps Tab inside an empty dialog without focusable controls", () => {
    render(
      <>
        <button type="button">Outside</button>
        <Overlay variant="dialog" label="Empty" onClose={vi.fn()}>
          <p>Nothing interactive</p>
        </Overlay>
      </>,
    );

    const dialog = screen.getByRole("dialog", { name: "Empty" });
    expect(document.activeElement).toBe(dialog);

    screen.getByRole("button", { name: "Outside" }).focus();
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(dialog);
  });

  it("always calls the latest onClose callback via a stable listener", () => {
    const firstClose = vi.fn();
    const secondClose = vi.fn();
    const { rerender } = render(
      <Overlay variant="dialog" label="Stable" onClose={firstClose}>
        <button type="button" data-overlay-close="">
          Close
        </button>
      </Overlay>,
    );

    rerender(
      <Overlay variant="dialog" label="Stable" onClose={secondClose}>
        <button type="button" data-overlay-close="">
          Close
        </button>
      </Overlay>,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(firstClose).not.toHaveBeenCalled();
    expect(secondClose).toHaveBeenCalledTimes(1);
  });
});
