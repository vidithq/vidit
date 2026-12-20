import { describe, expect, it } from "vitest";

import { buildClusterIndex, clusterLevel, clusterParents, levelTransition } from "./clusterIndex";

// The zoom the globe gives a planet of one size when the map centre sits at `lat`.
const globeZoom = (equatorZoom: number, lat: number) =>
  equatorZoom + Math.log2(Math.cos((lat * Math.PI) / 180));

const point = (lng: number, lat: number, kind?: string) => ({
  type: "Feature" as const,
  properties: kind ? { kind } : {},
  geometry: { type: "Point" as const, coordinates: [lng, lat] },
});

describe("clusterLevel", () => {
  it("is the floor of the map zoom at the reference latitude", () => {
    expect(clusterLevel(6.3, 45)).toBe(6);
    expect(clusterLevel(6.3, -45)).toBe(6);
  });

  it("stays the same while the globe rotates north or south", () => {
    const atKyiv = clusterLevel(globeZoom(7.4, 50.45), 50.45);
    expect(clusterLevel(globeZoom(7.4, 0), 0)).toBe(atKyiv);
    expect(clusterLevel(globeZoom(7.4, 70), 70)).toBe(atKyiv);
  });

  it("stays finite at the poles", () => {
    expect(Number.isFinite(clusterLevel(5, 90))).toBe(true);
  });
});

describe("buildClusterIndex", () => {
  it("counts the sites of a cluster apart from its total", () => {
    const index = buildClusterIndex([point(30, 50), point(30.001, 50), point(30, 50.001, "site")]);
    const [cluster] = index.getClusters([-180, -85, 180, 85], 2);
    expect(cluster.properties).toMatchObject({ point_count: 3, sites: 1 });
  });
});

describe("level transitions", () => {
  const WORLD: [number, number, number, number] = [-180, -85, 180, 85];
  // Two pairs 10 degrees apart: one cluster at level 1, two at level 4.
  const index = buildClusterIndex([point(30, 50), point(30.01, 50), point(40, 50), point(40.01, 50)]);
  const at = (level: number) => ({ index, level, features: index.getClusters(WORLD, level) });

  it("places each finer cluster under the coarser one it left", () => {
    const [coarse, fine] = [at(1), at(4)];
    expect(coarse.features).toHaveLength(1);
    expect(fine.features).toHaveLength(2);
    const parents = clusterParents(index, coarse.features, fine.features, 3);
    expect([...parents.values()]).toEqual([
      coarse.features[0].geometry.coordinates,
      coarse.features[0].geometry.coordinates,
    ]);
  });

  it("leaves out a feature both levels show", () => {
    expect(clusterParents(index, at(4).features, at(5).features, 1).size).toBe(0);
  });

  type Frame = ReturnType<ReturnType<typeof levelTransition>>;
  const read = (frame: Frame) =>
    frame.map((f) => {
      const { fade, count_opacity } = f.properties as { fade?: number; count_opacity?: number };
      return { at: f.geometry.coordinates, fade, count: count_opacity };
    });

  it("moves children out of their cluster on a zoom in, while it fades out", () => {
    const [coarse, fine] = [at(1), at(4)];
    const parent = coarse.features[0].geometry.coordinates;
    const own = fine.features.map((f) => f.geometry.coordinates);
    const zoomIn = levelTransition(coarse, fine);
    expect(read(zoomIn(0))).toEqual([
      { at: parent, fade: 1, count: 1 },
      { at: parent, fade: 0, count: 0 },
      { at: parent, fade: 0, count: 0 },
    ]);
    expect(read(zoomIn(1))).toEqual([
      { at: parent, fade: 0, count: 0 },
      { at: own[0], fade: 1, count: 1 },
      { at: own[1], fade: 1, count: 1 },
    ]);
  });

  it("gathers children on their cluster on a zoom out, while it fades in", () => {
    const [coarse, fine] = [at(1), at(4)];
    const parent = coarse.features[0].geometry.coordinates;
    const own = fine.features.map((f) => f.geometry.coordinates);
    const zoomOut = levelTransition(fine, coarse);
    expect(read(zoomOut(0))).toEqual([
      { at: parent, fade: 0, count: 0 },
      { at: own[0], fade: 1, count: 1 },
      { at: own[1], fade: 1, count: 1 },
    ]);
    expect(read(zoomOut(1))).toEqual([
      { at: parent, fade: 1, count: 1 },
      { at: parent, fade: 0, count: 0 },
      { at: parent, fade: 0, count: 0 },
    ]);
  });

  it("hides the count of a moving cluster until it nears its own position", () => {
    const zoomIn = levelTransition(at(1), at(4));
    expect(read(zoomIn(0.3)).slice(1).map((f) => f.count)).toEqual([0, 0]);
  });
});
