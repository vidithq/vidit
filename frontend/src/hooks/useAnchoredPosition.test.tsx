import { act, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useAnchoredPosition } from "./useAnchoredPosition";

function Anchored({ open = true, align }: { open?: boolean; align?: "start" | "end" }) {
  const anchorRef = useRef<HTMLButtonElement>(null);
  const floatingRef = useRef<HTMLDivElement>(null);
  const style = useAnchoredPosition({ open, anchorRef, floatingRef, align });
  return (
    <div data-testid="scroller">
      <button ref={anchorRef} type="button">
        Anchor
      </button>
      <div ref={floatingRef} style={style}>
        Panel
      </div>
    </div>
  );
}

/** Puts a 60x30 anchor at (`left`, `top`) and returns where a 150x`height` panel lands. */
function placeAt(
  top: number,
  left: number,
  { height = 200, align }: { height?: number; align?: "start" | "end" } = {},
) {
  vi.spyOn(HTMLButtonElement.prototype, "getBoundingClientRect").mockReturnValue(
    DOMRect.fromRect({ x: left, y: top, width: 60, height: 30 }),
  );
  vi.spyOn(HTMLDivElement.prototype, "offsetWidth", "get").mockReturnValue(150);
  vi.spyOn(HTMLDivElement.prototype, "offsetHeight", "get").mockReturnValue(height);
  const { unmount } = render(<Anchored align={align} />);
  const { top: placedTop, bottom, left: placedLeft } = screen.getByText("Panel").style;
  unmount();
  return { top: placedTop, bottom, left: placedLeft };
}

describe("useAnchoredPosition", () => {
  beforeEach(() => {
    vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(document.documentElement, "clientHeight", "get").mockReturnValue(600);
  });
  afterEach(() => vi.restoreAllMocks());

  it("opens 4px below the anchor, at its left edge", () => {
    expect(placeAt(100, 200)).toEqual({ top: "134px", bottom: "", left: "200px" });
  });

  it("ends at the anchor's right edge with align end", () => {
    expect(placeAt(100, 200, { align: "end" }).left).toBe(`${260 - 150}px`);
  });

  it("opens above when the room below is short and the room above larger", () => {
    const { top, bottom } = placeAt(500, 200);
    expect(top).toBe("");
    expect(bottom).toBe(`${600 - (500 - 4)}px`);
  });

  it("stays below when neither side fits and below holds more, inside the viewport", () => {
    expect(placeAt(100, 200, { height: 590 }).top).toBe("8px");
  });

  it("shifts sideways to stay 8px inside the viewport", () => {
    expect(placeAt(100, 950).left).toBe(`${1000 - 8 - 150}px`);
    expect(placeAt(100, 0, { align: "end" }).left).toBe("8px");
  });

  it("does not run a continuous animation frame loop while idle", () => {
    const raf = vi.spyOn(window, "requestAnimationFrame");
    vi.spyOn(HTMLButtonElement.prototype, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 200, y: 100, width: 60, height: 30 }),
    );
    vi.spyOn(HTMLDivElement.prototype, "offsetWidth", "get").mockReturnValue(150);
    vi.spyOn(HTMLDivElement.prototype, "offsetHeight", "get").mockReturnValue(200);

    render(<Anchored />);
    expect(screen.getByText("Panel").style.top).toBe("134px");
    expect(raf).not.toHaveBeenCalled();
  });

  it("coalesces scroll and resize bursts into one frame and repositions on nested scroll", () => {
    const frames: FrameRequestCallback[] = [];
    let nextFrameId = 0;
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      frames.push(cb);
      return ++nextFrameId;
    });
    const caf = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    let anchorY = 100;
    vi.spyOn(HTMLButtonElement.prototype, "getBoundingClientRect").mockImplementation(() =>
      DOMRect.fromRect({ x: 200, y: anchorY, width: 60, height: 30 }),
    );
    vi.spyOn(HTMLDivElement.prototype, "offsetWidth", "get").mockReturnValue(150);
    vi.spyOn(HTMLDivElement.prototype, "offsetHeight", "get").mockReturnValue(200);

    const { rerender } = render(<Anchored />);
    expect(screen.getByText("Panel").style.top).toBe("134px");

    anchorY = 180;
    // Scroll fired on a nested container reaches window only in capture phase.
    fireEvent.scroll(screen.getByTestId("scroller"));
    fireEvent(window, new Event("resize"));
    expect(raf).toHaveBeenCalledTimes(1);

    act(() => {
      frames.shift()?.(16);
    });
    expect(screen.getByText("Panel").style.top).toBe("214px");
    expect(raf).toHaveBeenCalledTimes(1);

    // A pending frame is cancelled when the floating element closes.
    fireEvent(window, new Event("resize"));
    expect(raf).toHaveBeenCalledTimes(2);
    rerender(<Anchored open={false} />);
    expect(caf).toHaveBeenCalledWith(2);
  });

  it("repositions when ResizeObserver reports a size change on anchor or floating element", () => {
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      frames.push(cb);
      return frames.length;
    });

    const observed: Element[] = [];
    const callbacks: ResizeObserverCallback[] = [];
    const disconnect = vi.fn();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: ResizeObserverCallback) {
          callbacks.push(cb);
        }
        observe(el: Element) {
          observed.push(el);
        }
        unobserve() {}
        disconnect() {
          disconnect();
        }
      },
    );

    let panelHeight = 200;
    vi.spyOn(HTMLButtonElement.prototype, "getBoundingClientRect").mockReturnValue(
      DOMRect.fromRect({ x: 200, y: 350, width: 60, height: 30 }),
    );
    vi.spyOn(HTMLDivElement.prototype, "offsetWidth", "get").mockReturnValue(150);
    vi.spyOn(HTMLDivElement.prototype, "offsetHeight", "get").mockImplementation(
      () => panelHeight,
    );

    const { unmount } = render(<Anchored />);
    expect(observed).toHaveLength(2);
    expect(screen.getByText("Panel").style.top).toBe("384px");

    panelHeight = 280;
    callbacks[0]?.([], {} as ResizeObserver);
    act(() => {
      frames.shift()?.(16);
    });
    expect(screen.getByText("Panel").style.bottom).toBe(`${600 - (350 - 4)}px`);

    unmount();
    expect(disconnect).toHaveBeenCalledTimes(1);
  });
});
