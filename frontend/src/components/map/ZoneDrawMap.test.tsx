import type { ReactNode } from "react";
import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./Map", () => ({
  default: ({ children }: { children?: ReactNode }) => <div data-testid="map">{children}</div>,
}));

type Listener = (e: unknown) => void;
let listeners: { type: string; layers: unknown; fn: Listener }[] = [];
const canvas = document.createElement("canvas");
let layersPresent = true;
const queryRenderedFeatures = vi.fn(() => []);
const fakeMap = {
  getCanvas: () => canvas,
  getLayer: () => (layersPresent ? {} : null),
  project: ([x, y]: [number, number]) => ({ x, y }),
  queryRenderedFeatures,
  on: (type: string, a: unknown, b?: Listener) =>
    listeners.push(b ? { type, layers: a, fn: b } : { type, layers: null, fn: a as Listener }),
  off: (type: string, a: unknown, b?: Listener) => {
    const fn = b ?? a;
    listeners = listeners.filter((l) => !(l.type === type && l.fn === fn));
  },
};

vi.mock("react-map-gl/maplibre", () => ({
  useMap: () => ({ current: fakeMap }),
  Source: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  Layer: () => null,
}));

import ZoneDrawMap from "./ZoneDrawMap";
import type { DrawState } from "@/lib/siteZone";

function fire(
  type: string,
  {
    lng = 0,
    lat = 0,
    wrappedLng = lng,
    wrappedLat = lat,
    x = 100,
    y = 100,
    features = [],
    onLayer = false,
  }: {
    lng?: number;
    lat?: number;
    wrappedLng?: number;
    wrappedLat?: number;
    x?: number;
    y?: number;
    features?: unknown[];
    onLayer?: boolean;
  } = {},
) {
  const event = {
    type,
    point: { x, y },
    lngLat: {
      lng,
      lat,
      wrap: () => ({ lng: wrappedLng, lat: wrappedLat }),
    },
    features,
    originalEvent: { preventDefault: () => {} },
    preventDefault: () => {},
  };
  for (const l of listeners.filter((item) => item.type === type && (item.layers !== null) === onLayer)) {
    l.fn(event);
  }
}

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
  listeners = [];
  layersPresent = true;
  queryRenderedFeatures.mockReset().mockReturnValue([]);
});

describe("<ZoneDrawMap>", () => {
  it("guards queryRenderedFeatures with getLayer before querying on closed click", () => {
    layersPresent = false;
    const onChange = vi.fn();
    render(<ZoneDrawMap state={CLOSED_TRIANGLE} onChange={onChange} />);

    fire("click", { x: 50, y: 50 });

    expect(queryRenderedFeatures).not.toHaveBeenCalled();
    expect(onChange).toHaveBeenCalledWith({ ...CLOSED_TRIANGLE, selected: null }, undefined);
  });

  it("applies .wrap() to lngLat when adding a vertex", () => {
    const onChange = vi.fn();
    render(<ZoneDrawMap state={{ vertices: [], closed: false, selected: null }} onChange={onChange} />);

    fire("click", { lng: 195, lat: 45, wrappedLng: -165, wrappedLat: 45 });

    expect(onChange).toHaveBeenCalledWith(
      { vertices: [[-165, 45]], closed: false, selected: null },
      undefined,
    );
  });

  it("keeps stateRef synchronous across midpoint grab and immediate drag", () => {
    const onChange = vi.fn();
    render(<ZoneDrawMap state={CLOSED_TRIANGLE} onChange={onChange} />);

    fire("mousedown", {
      onLayer: true,
      features: [{ properties: { edge: 0 } }],
      lng: 195,
      lat: 10,
      wrappedLng: -165,
      wrappedLat: 10,
    });
    fire("mousemove", {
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
