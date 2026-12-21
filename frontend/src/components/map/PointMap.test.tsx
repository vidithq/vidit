import type { ReactNode } from "react";
import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMap, mapStub } from "@/test/maplibreStub";

// No map in jsdom: the stub records its props and mounts its children; the map is a fake that
// keeps its listeners, so a test fires MapLibre's events by hand.
const mapProps = vi.fn();
vi.mock("./Map", () => ({
  default: ({ children, ...props }: { children?: ReactNode }) => {
    mapProps(props);
    return <div data-testid="map">{children}</div>;
  },
}));

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

import PointMap from "./PointMap";

let onPin = false;

beforeEach(() => {
  onPin = false;
  mapProps.mockClear();
  fakeMap.getLayer.mockReturnValue({});
  fakeMap.queryRenderedFeatures.mockImplementation(() => (onPin ? [{}] : []));
});

describe("<PointMap>", () => {
  it("moves the pin where the map is clicked, but not on a click on the pin itself", () => {
    const onPick = vi.fn();
    render(<PointMap point={{ lat: 48.5, lng: 37.8 }} onPick={onPick} />);
    mapStub.fire("click", { lat: 48.6, lng: 37.9 });
    expect(onPick).toHaveBeenCalledWith({ lat: 48.6, lng: 37.9 });

    onPick.mockClear();
    onPin = true;
    mapStub.fire("click", { lat: 48.6, lng: 37.9 });
    expect(onPick).not.toHaveBeenCalled();
  });

  it("drags the pin, holding the map's own pan, until the button is released", () => {
    const onPick = vi.fn();
    render(<PointMap point={{ lat: 48.5, lng: 37.8 }} onPick={onPick} />);
    mapStub.fire("mousemove", { lat: 1, lng: 1 });
    expect(onPick).not.toHaveBeenCalled();

    expect(mapStub.fire("mousedown", { onLayer: true }).map).toBe(true);
    expect(mapStub.canvas.style.cursor).toBe("grabbing");
    mapStub.fire("mousemove", { lat: 48.51, lng: 37.81 });
    mapStub.fire("mousemove", { lat: 48.52, lng: 37.82 });
    expect(onPick.mock.calls).toEqual([
      [{ lat: 48.51, lng: 37.81 }],
      [{ lat: 48.52, lng: 37.82 }],
    ]);

    mapStub.fire("mouseup");
    mapStub.fire("mousemove", { lat: 2, lng: 2 });
    expect(onPick).toHaveBeenCalledTimes(2);
    expect(mapStub.canvas.style.cursor).toBe("");
  });

  it("drags the pin under one finger", () => {
    const onPick = vi.fn();
    render(<PointMap point={{ lat: 48.5, lng: 37.8 }} onPick={onPick} />);
    mapStub.fire("touchstart", { onLayer: true });
    mapStub.fire("touchmove", { lat: 48.53, lng: 37.83 });
    mapStub.fire("touchend");
    expect(onPick).toHaveBeenCalledWith({ lat: 48.53, lng: 37.83 });
  });

  it("frames the circle bounds when radiusM is provided", () => {
    render(<PointMap point={{ lat: 48.5, lng: 37.8 }} radiusM={1400} pinPreview={false} />);
    const passed = mapProps.mock.calls.at(-1)?.[0];
    expect(passed.points).toEqual([]);
    expect(passed.fitBounds).toBeDefined();
    expect(passed.fitBounds.north).toBeGreaterThan(48.5);
    expect(passed.fitBounds.south).toBeLessThan(48.5);
    expect(passed.fitBounds.east).toBeGreaterThan(37.8);
    expect(passed.fitBounds.west).toBeLessThan(37.8);
    expect(passed.fitMaxZoom).toBe(15);
    expect(passed.pinPreview).toBe(false);
  });
});
