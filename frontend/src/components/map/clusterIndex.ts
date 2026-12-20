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
