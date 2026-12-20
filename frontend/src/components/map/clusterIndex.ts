import Supercluster, { type PointFeature } from "supercluster";
import type { Feature, GeoJsonProperties, Point } from "geojson";

import { CLUSTER_MAX_ZOOM } from "./layers";

/** Distance, in px at the clustering zoom, within which points join one cluster. */
const CLUSTER_RADIUS_PX = 50;
/** Latitude at which the points cluster at the map zoom. */
const CLUSTER_REFERENCE_LAT = 45;
/** Web Mercator, which the clustering uses, ends at this latitude. */
const MERCATOR_MAX_LAT = 85.0511;

function mercatorScale(lat: number): number {
  return Math.cos((Math.min(Math.abs(lat), MERCATOR_MAX_LAT) * Math.PI) / 180);
}

/** Zoom levels between the map zoom and the clustering zoom, for the latitude of the map centre.
 *  The globe lowers the map zoom as the centre leaves the equator, to hold the planet at one
 *  size. Adding this shift removes that term, so a rotation keeps the clusters it shows. */
export function latitudeShift(lat: number): number {
  return Math.log2(mercatorScale(CLUSTER_REFERENCE_LAT) / mercatorScale(lat));
}

/** The integer zoom the points cluster at, for a map zoom and the latitude of the map centre. */
export function clusterLevel(zoom: number, lat: number): number {
  return Math.max(0, Math.floor(zoom + latitudeShift(lat)));
}

export type ClusterIndex = Supercluster<NonNullable<GeoJsonProperties>, { sites: number }>;

/** Clusters of the event points and the sites among them: a cluster counts its sites apart from
 *  its total. */
export function buildClusterIndex(features: Feature<Point>[]): ClusterIndex {
  const index: ClusterIndex = new Supercluster({
    radius: CLUSTER_RADIUS_PX,
    maxZoom: CLUSTER_MAX_ZOOM,
    map: (properties) => ({ sites: properties.kind === "site" ? 1 : 0 }),
    reduce: (cluster, properties) => {
      cluster.sites += properties.sites;
    },
  });
  return index.load(features as PointFeature<NonNullable<GeoJsonProperties>>[]);
}

export type ClusterFeature = ReturnType<ClusterIndex["getClusters"]>[number];
type Position = [number, number];

/** What stays one feature from level to level: a cluster by its id, a lone point by its
 *  properties, which the index hands back as the same object at every level. */
function featureKey(feature: ClusterFeature): unknown {
  return feature.properties.cluster ? feature.properties.cluster_id : feature.properties;
}

/** The features of a finer level that sit under a cluster of a coarser one, each with the position
 *  of that cluster. A feature both levels show is left out. `depth` is the number of levels between
 *  the two: each step down the index crosses at least one. */
export function clusterParents(
  index: ClusterIndex,
  coarse: ClusterFeature[],
  fine: ClusterFeature[],
  depth: number,
): Map<unknown, Position> {
  const fineKeys = new Set(fine.map(featureKey));
  const parents = new Map<unknown, Position>();
  const descend = (clusterId: number, position: Position, left: number) => {
    for (const child of index.getChildren(clusterId)) {
      const key = featureKey(child);
      if (fineKeys.has(key)) parents.set(key, position);
      else if (left > 1 && child.properties.cluster) {
        descend(child.properties.cluster_id, position, left - 1);
      }
    }
  };
  for (const feature of coarse) {
    if (!feature.properties.cluster || fineKeys.has(featureKey(feature))) continue;
    descend(feature.properties.cluster_id, feature.geometry.coordinates as Position, depth);
  }
  return parents;
}

/** The clusters of one level, as the map shows them. */
export interface ClusterLevel {
  index: ClusterIndex;
  level: number;
  features: ClusterFeature[];
}

/** How far from its own position a moving cluster starts to show its count. */
const COUNT_SETTLE = 0.2;

/** The features to draw at progress `t` (0 to 1) of a change of level. On a zoom in, the children
 *  leave the position of their cluster for their own while it fades out; on a zoom out, they gather
 *  on it while it fades in. A feature in transition carries `fade`, its opacity, and
 *  `count_opacity`: a child shows its count only close to its own position, so the counts of
 *  clusters that overlap on the way stay hidden. */
export function levelTransition(from: ClusterLevel, to: ClusterLevel): (t: number) => ClusterFeature[] {
  const zoomIn = to.level > from.level;
  const [coarse, fine] = zoomIn ? [from, to] : [to, from];
  const parents = clusterParents(
    to.index,
    coarse.features,
    fine.features,
    Math.abs(to.level - from.level),
  );
  const fineKeys = new Set(fine.features.map(featureKey));
  const merged = coarse.features.filter((f) => !fineKeys.has(featureKey(f)));
  return (t) => {
    const eased = 1 - (1 - t) ** 3;
    // 0 with the children at their own positions, 1 with them on their cluster.
    const gathered = zoomIn ? 1 - eased : eased;
    const childFade = 1 - gathered ** 2;
    const childCount = Math.max(0, 1 - gathered / COUNT_SETTLE);
    return [
      ...merged.map((f) => ({
        ...f,
        properties: { ...f.properties, fade: gathered, count_opacity: gathered },
      })),
      ...fine.features.map((f) => {
        const parent = parents.get(featureKey(f));
        if (!parent) return f;
        const [lng, lat] = f.geometry.coordinates;
        // The short way round the antimeridian.
        const dLng = ((parent[0] - lng + 540) % 360) - 180;
        return {
          ...f,
          properties: { ...f.properties, fade: childFade, count_opacity: childCount },
          geometry: {
            type: "Point" as const,
            coordinates: [lng + dLng * gathered, lat + (parent[1] - lat) * gathered],
          },
        };
      }),
    ];
  };
}
