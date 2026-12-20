import { describe, expect, it } from "vitest";

import { buildClusterIndex, clusterLevel } from "./clusterIndex";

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
