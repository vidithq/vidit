import type { ReactNode } from "react";
import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMap, mapStub } from "@/test/maplibreStub";

vi.mock("./Map", () => ({
  default: ({ children }: { children?: ReactNode }) => <div data-testid="map">{children}</div>,
}));

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

import ZoneDrawMap from "./ZoneDrawMap";
import type { DrawState } from "@/lib/siteZone";

const CLOSED_TRIANGLE: DrawState = {
  vertices: [
    [10, 10],
    [20, 10],
    [15, 20],
  ],
  closed: true,
  selected: 0,
};

beforeEach(() => {
  fakeMap.getLayer.mockReturnValue({});
  fakeMap.queryRenderedFeatures.mockReturnValue([]);
});

describe("<ZoneDrawMap>", () => {
  it("guards queryRenderedFeatures with getLayer before querying on closed click", () => {
    fakeMap.getLayer.mockReturnValue(null);
    const onChange = vi.fn();
    render(<ZoneDrawMap state={CLOSED_TRIANGLE} onChange={onChange} />);

    mapStub.fire("click", { x: 50, y: 50 });

    expect(fakeMap.queryRenderedFeatures).not.toHaveBeenCalled();
    expect(onChange).toHaveBeenCalledWith({ ...CLOSED_TRIANGLE, selected: null }, undefined);
  });

  it("applies .wrap() to lngLat when adding a vertex", () => {
    const onChange = vi.fn();
    render(<ZoneDrawMap state={{ vertices: [], closed: false, selected: null }} onChange={onChange} />);

    mapStub.fire("click", { lng: 195, lat: 45, wrappedLng: -165, wrappedLat: 45 });

    expect(onChange).toHaveBeenCalledWith(
      { vertices: [[-165, 45]], closed: false, selected: null },
      undefined,
    );
  });

  it("keeps stateRef synchronous across midpoint grab and immediate drag", () => {
    const onChange = vi.fn();
    render(<ZoneDrawMap state={CLOSED_TRIANGLE} onChange={onChange} />);

    mapStub.fire("mousedown", {
      onLayer: true,
      features: [{ properties: { edge: 0 } }],
      lng: 195,
      lat: 10,
      wrappedLng: -165,
      wrappedLat: 10,
    });
    mapStub.fire("mousemove", {
      lng: 196,
      lat: 12,
      wrappedLng: -164,
      wrappedLat: 12,
    });

    expect(onChange).toHaveBeenCalledTimes(2);
    expect(onChange.mock.calls[0]).toEqual([
      {
        vertices: [
          [10, 10],
          [-165, 10],
          [20, 10],
          [15, 20],
        ],
        closed: true,
        selected: 1,
      },
      undefined,
    ]);
    expect(onChange.mock.calls[1]).toEqual([
      {
        vertices: [
          [10, 10],
          [-164, 12],
          [20, 10],
          [15, 20],
        ],
        closed: true,
        selected: 1,
      },
      true,
    ]);
  });
});
