import { describe, expect, it } from "vitest";
import type { MapPoint } from "@/types";
import {
  VIEWPORT_PADDING,
  WORLD_BOUNDS,
  boundsContain,
  boundsTest,
  coordsBounds,
  hasFiniteCoords,
  normalizeBounds,
  padBounds,
  pointsBounds,
  positionsBounds,
  toBboxParam,
  type MapBounds,
} from "./viewport";

const UKRAINE: MapBounds = { south: 45, west: 30, north: 50, east: 40 };

describe("normalizeBounds", () => {
  it("passes an in-range viewport through", () => {
    expect(normalizeBounds(UKRAINE)).toEqual(UKRAINE);
  });

  it("shifts an unwrapped viewport back into range", () => {
    // Panning east past the antimeridian: MapLibre keeps counting up.
    expect(normalizeBounds({ south: 0, west: 190, north: 10, east: 200 })).toEqual({
      south: 0,
      west: -170,
      north: 10,
      east: -160,
    });
  });

  it("widens a viewport that straddles the antimeridian", () => {
    // The endpoint models no west > east box: the whole range is correct, dropping half the
    // viewport is not.
    expect(normalizeBounds({ south: 0, west: 170, north: 10, east: 190 })).toEqual({
      south: 0,
      west: -180,
      north: 10,
      east: 180,
    });
  });

  it("widens a wrapped longitude pair, which the globe projection can report", () => {
    expect(normalizeBounds({ south: 0, west: 170, north: 10, east: -170 })).toEqual({
      south: 0,
      west: -180,
      north: 10,
      east: 180,
    });
  });

  it("falls back to the full range when a value is not finite", () => {
    // `getBounds()` before the map has a size answers NaN, which would 422 the fetch.
    expect(normalizeBounds({ south: NaN, west: 30, north: NaN, east: 40 })).toEqual({
      south: -90,
      west: 30,
      north: 90,
      east: 40,
    });
    expect(normalizeBounds({ south: 45, west: NaN, north: 50, east: NaN })).toEqual({
      south: 45,
      west: -180,
      north: 50,
      east: 180,
    });
  });

  it("clamps a zoomed-out viewport to the valid ranges", () => {
    expect(normalizeBounds({ south: -120, west: -400, north: 120, east: 400 })).toEqual({
      south: -90,
      west: -180,
      north: 90,
      east: 180,
    });
  });
});

describe("padBounds", () => {
  it("grows the box by the padding factor on every side", () => {
    const padded = padBounds(UKRAINE);
    expect(padded.south).toBeCloseTo(45 - 5 * VIEWPORT_PADDING);
    expect(padded.north).toBeCloseTo(50 + 5 * VIEWPORT_PADDING);
    expect(padded.west).toBeCloseTo(30 - 10 * VIEWPORT_PADDING);
    expect(padded.east).toBeCloseTo(40 + 10 * VIEWPORT_PADDING);
  });

  it("never pads past the valid ranges", () => {
    const padded = padBounds({ south: -89, west: -179, north: 89, east: 179 });
    expect(padded.south).toBe(-90);
    expect(padded.north).toBe(90);
    expect(padded.west).toBe(-180);
    expect(padded.east).toBe(180);
  });
});

describe("boundsContain", () => {
  const covered = padBounds(UKRAINE);

  it("accepts a pan the padding already covers, so no refetch fires", () => {
    expect(boundsContain(covered, { south: 45.5, west: 30.5, north: 50.5, east: 40.5 })).toBe(true);
  });

  it("rejects a pan past the padding", () => {
    expect(boundsContain(covered, { south: 45, west: 30, north: 50, east: 43 })).toBe(false);
  });

  it("rejects a zoom-out, which widens the viewport past what was fetched", () => {
    expect(boundsContain(covered, { south: 40, west: 25, north: 55, east: 45 })).toBe(false);
  });
});

describe("boundsTest", () => {
  it("holds the coordinates inside the viewport, edges included", () => {
    const holds = boundsTest(UKRAINE);
    expect(holds(48, 35)).toBe(true);
    expect(holds(45, 30)).toBe(true);
    expect(holds(44.9, 35)).toBe(false);
    expect(holds(48, 40.1)).toBe(false);
  });

  it("reads an unwrapped viewport in range", () => {
    const holds = boundsTest({ south: 0, west: 190, north: 10, east: 200 });
    expect(holds(5, -165)).toBe(true);
    expect(holds(5, 165)).toBe(false);
  });

  it("holds every longitude when the globe shows both sides of the antimeridian", () => {
    expect(boundsTest({ south: -60, west: 100, north: 60, east: -100 })(0, 0)).toBe(true);
  });
});

describe("toBboxParam", () => {
  it("serialises in the south,west,north,east order the endpoint parses", () => {
    expect(toBboxParam(UKRAINE)).toBe("45,30,50,40");
  });

  it("never emits a non-finite value, which the endpoint would 422", () => {
    const param = toBboxParam({ south: NaN, west: NaN, north: NaN, east: NaN });
    expect(param).toBe("-90,-180,90,180");
  });

  it("rounds outward, so the string never describes a smaller box", () => {
    const param = toBboxParam({
      south: 45.000059,
      west: 30.000059,
      north: 50.000011,
      east: 40.000011,
    });
    const [south, west, north, east] = param.split(",").map(Number);
    expect(south).toBeLessThanOrEqual(45.000059);
    expect(west).toBeLessThanOrEqual(30.000059);
    expect(north).toBeGreaterThanOrEqual(50.000011);
    expect(east).toBeGreaterThanOrEqual(40.000011);
  });

  it("collapses sub-precision jitter onto one value, so the server cache hits", () => {
    const a = toBboxParam({ south: 45.000001, west: 30, north: 50, east: 40 });
    const b = toBboxParam({ south: 45.000002, west: 30, north: 50, east: 40 });
    expect(a).toBe(b);
  });

  // `pointsBounds` for a set straddling the antimeridian is unwrapped (`east` past 180), which
  // `parse_bbox` rejects.
  it("widens an unwrapped crossing box to the full longitude range", () => {
    expect(toBboxParam({ south: 64, west: 179, north: 65, east: 181 })).toBe(
      "64,-180,65,180"
    );
  });
});

// Pins the `services/event_filters.parse_bbox` contract, not the literal: four numbers in
// `south,west,north,east` order, in range, covering the planet. The profile's coverage map
// sends this value.
describe("WORLD_BOUNDS", () => {
  it("serialises to a box parse_bbox accepts that leaves no coordinate out", () => {
    const parts = toBboxParam(WORLD_BOUNDS).split(",").map(Number);
    expect(parts).toHaveLength(4);
    expect(parts.every(Number.isFinite)).toBe(true);

    const [south, west, north, east] = parts;
    expect(south).toBeGreaterThanOrEqual(-90);
    expect(north).toBeLessThanOrEqual(90);
    expect(west).toBeGreaterThanOrEqual(-180);
    expect(east).toBeLessThanOrEqual(180);
    expect(south).toBeLessThanOrEqual(north);
    expect(west).toBeLessThanOrEqual(east);

    for (const [lat, lng] of [
      [-90, -180],
      [90, 180],
      [48.5, 35.0],
      [-33.9, -70.6],
    ]) {
      expect(lat).toBeGreaterThanOrEqual(south);
      expect(lat).toBeLessThanOrEqual(north);
      expect(lng).toBeGreaterThanOrEqual(west);
      expect(lng).toBeLessThanOrEqual(east);
    }
  });
});

function point(lat: number, lng: number): MapPoint {
  return ["id", lat, lng, null, "2026-01-01", 0];
}

const BROKEN = ["id", Number.NaN, Number.NaN, null, "2026-01-01", 0] as MapPoint;

describe("pointsBounds", () => {
  it("returns null for an empty set", () => {
    expect(pointsBounds([])).toBeNull();
  });

  it("encloses every point", () => {
    expect(
      pointsBounds([point(48.5, 35.0), point(50.4, 30.5), point(46.6, 32.6)]),
    ).toEqual({ south: 46.6, west: 30.5, north: 50.4, east: 35.0 });
  });

  it("returns a degenerate box for a single point", () => {
    expect(pointsBounds([point(48.5, 35.0)])).toEqual({
      south: 48.5,
      west: 35.0,
      north: 48.5,
      east: 35.0,
    });
  });

  it("handles both hemispheres", () => {
    expect(pointsBounds([point(-33.9, -70.6), point(15.3, 44.2)])).toEqual({
      south: -33.9,
      west: -70.6,
      north: 15.3,
      east: 44.2,
    });
  });

  it("skips non-finite coordinates instead of poisoning the box", () => {
    expect(pointsBounds([BROKEN, point(48.5, 35.0)])).toEqual({
      south: 48.5,
      west: 35.0,
      north: 48.5,
      east: 35.0,
    });
  });

  it("returns null when no point carries a usable coordinate", () => {
    expect(pointsBounds([BROKEN])).toBeNull();
  });

  // The shorter-arc rule: plain min/max would return a ~358-degree box and frame two neighbouring
  // points as a world view. The box comes back unwrapped for MapLibre; `toBboxParam` widens it for a
  // request.
  it("crosses the antimeridian on the short arc rather than spanning the globe", () => {
    expect(pointsBounds([point(65.0, 179.0), point(64.0, -179.0)])).toEqual({
      south: 64,
      west: 179,
      north: 65,
      east: 181,
    });
  });

  it("keeps the plain box when the widest gap already straddles the seam", () => {
    expect(pointsBounds([point(48.5, -5.0), point(50.4, 12.0)])).toEqual({
      south: 48.5,
      west: -5,
      north: 50.4,
      east: 12,
    });
  });

  it("picks the widest gap when several points sit across the seam", () => {
    expect(
      pointsBounds([point(1, 170), point(2, 178), point(3, -178), point(4, -170)]),
    ).toEqual({ south: 1, west: 170, north: 4, east: 190 });
  });

  it("falls back to the plain box for points spread evenly around the globe", () => {
    expect(
      pointsBounds([point(0, -180), point(0, -90), point(0, 0), point(0, 90)]),
    ).toEqual({ south: 0, west: -180, north: 0, east: 90 });
  });
});

describe("coordsBounds and positionsBounds", () => {
  it("boxes GeoJSON [lng, lat] positions across the antimeridian and returns null when empty", () => {
    expect(positionsBounds([])).toBeNull();
    expect(
      positionsBounds([
        [30, 10],
        [30.01, 10],
        [30.01, 10.01],
        [30, 10.01],
      ]),
    ).toEqual({ south: 10, west: 30, north: 10.01, east: 30.01 });
    expect(
      positionsBounds([
        [179, 64],
        [-179, 65],
      ]),
    ).toEqual({ south: 64, west: 179, north: 65, east: 181 });
    expect(coordsBounds([[NaN, 10], [50, 30]])).toEqual({
      south: 50,
      west: 30,
      north: 50,
      east: 30,
    });
  });
});

describe("hasFiniteCoords", () => {
  it("accepts a usable pair and rejects a broken one", () => {
    expect(hasFiniteCoords(point(48.5, 35.0))).toBe(true);
    expect(hasFiniteCoords(BROKEN)).toBe(false);
  });
});
