import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { mapStub } from "@/test/maplibreStub";

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

import { useLayerDrag, type LayerDrag } from "./useLayerDrag";

const LAYERS = ["handles"];

function Harness(props: LayerDrag) {
  useLayerDrag(LAYERS, props);
  return null;
}

describe("useLayerDrag", () => {
  it("drags under one finger, holding the map's pan and the page's scroll, until it lifts", () => {
    const drag = vi.fn();
    render(<Harness grab={() => true} drag={drag} />);

    expect(mapStub.fire("touchstart", { onLayer: true }).map).toBe(true);
    expect(mapStub.canvas.style.cursor).toBe("grabbing");
    expect(mapStub.fire("touchmove").page).toBe(true);
    expect(drag).toHaveBeenCalledTimes(1);

    mapStub.fire("touchend");
    expect(mapStub.fire("touchmove").page).toBe(false);
    expect(drag).toHaveBeenCalledTimes(1);
    expect(mapStub.canvas.style.cursor).toBe("");
  });

  it("leaves a two-finger gesture to the map", () => {
    const grab = vi.fn(() => true);
    const drag = vi.fn();
    render(<Harness grab={grab} drag={drag} />);

    expect(mapStub.fire("touchstart", { onLayer: true, fingers: 2 }).map).toBe(false);
    expect(mapStub.fire("touchmove", { fingers: 2 }).page).toBe(false);
    expect(grab).not.toHaveBeenCalled();
    expect(drag).not.toHaveBeenCalled();
  });

  it("leaves a press the caller refuses to the map", () => {
    const drag = vi.fn();
    render(<Harness grab={() => false} drag={drag} canGrab={() => false} />);

    mapStub.fire("mouseenter", { onLayer: true });
    expect(mapStub.canvas.style.cursor).toBe("");
    expect(mapStub.fire("touchstart", { onLayer: true }).map).toBe(false);
    mapStub.fire("touchmove");
    expect(drag).not.toHaveBeenCalled();
  });

  it("calls the latest handlers, keeping the drag under way across renders", () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(<Harness grab={() => true} drag={first} />);
    mapStub.fire("mousedown", { onLayer: true });
    rerender(<Harness grab={() => true} drag={second} />);
    mapStub.fire("mousemove");
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });
});
