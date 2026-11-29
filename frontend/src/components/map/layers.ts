import { useEffect, useRef } from "react";
import { useMap } from "react-map-gl/maplibre";
import type { FeatureCollection } from "geojson";
import type { ExpressionSpecification, Map as MapLibreMap, SymbolLayerSpecification } from "maplibre-gl";

import type { paletteMapColors } from "@/lib/palette";
import type { Zone } from "@/lib/sites";
import type { Brightness } from "./basemap";
import { CLUSTER_MAX_ZOOM } from "./stack";

/** Layer ids of the event pins, shared with the site layers that must stay under them. The
 *  cluster layer is the lowest of them. */
export const CLUSTER_LAYER = "clusters";
export const CLUSTER_COUNT_LAYER = "cluster-count";
export const STACK_LAYER = "stacks-circle";
export const STACK_COUNT_LAYER = "stacks-count";
export const SELECTED_POINT_LAYER = "points-selected";
export const POINT_LAYER = "points-circle";
export const POINT_LAYERS = [SELECTED_POINT_LAYER, POINT_LAYER];

/** A lone site's ring, and the ring around a cluster that holds a site, in the event points
 *  source. */
export const SITE_POINT_LAYER = "sites-point";
export const SITE_RING_LAYER = "sites-cluster-ring";

/** Below this zoom each site is a point in the event clusters and no zone draws; from it the zones
 *  alone stand for the sites. */
export const SITE_POINT_MAX_ZOOM = 10;

export const EMPTY_GEOJSON: FeatureCollection<never, never> = {
  type: "FeatureCollection",
  features: [],
};

// Opacity of a pin in `dimmedIds`: behind its neighbours, still on the map.
export const DIMMED_OPACITY = 0.35;

export interface MapSite {
  id: string;
  zone: Zone;
  centroid: { lat: number; lng: number };
}

/** Shared paint specification for dashed reference/previous site zones. */
export function dashedZonePaint(color: string, opacity?: number) {
  return {
    "line-color": color,
    "line-width": 1.5,
    "line-dasharray": [3, 2] as [number, number],
    ...(opacity !== undefined ? { "line-opacity": opacity } : {}),
  };
}

/** Runs `apply(raw)` on mount and on every `styledata` event to keep overlay layers ordered. */
export function useStyleOrder(apply: (raw: MapLibreMap) => void) {
  const { current: map } = useMap();
  const applyRef = useRef(apply);
  useEffect(() => {
    applyRef.current = apply;
  }, [apply]);

  useEffect(() => {
    if (!map) return;
    const raw = map.getMap();
    const order = () => applyRef.current(raw);
    order();
    raw.on("styledata", order);
    return () => {
      raw.off("styledata", order);
    };
  }, [map]);
}

/** Keeps `layerIds` under the event pins: a layer mounted after the pins (a toggled layer) lands on
 *  top of the style, so it is moved down on every style change that leaves it above them. */
export function useUnderEventPins(layerIds: readonly string[]) {
  const key = layerIds.join("|");
  useStyleOrder((raw) => {
    if (!raw.getLayer(CLUSTER_LAYER)) return;
    const stack = raw.getLayersOrder();
    const bottom = stack.indexOf(CLUSTER_LAYER);
    for (const id of key.split("|")) {
      if (stack.indexOf(id) > bottom) raw.moveLayer(id, CLUSTER_LAYER);
    }
  });
}

/** Every layer a tap can target (a query returns matches topmost first whatever the order here). */
const TAP_TARGET_LAYERS = [CLUSTER_LAYER, SITE_RING_LAYER, STACK_LAYER, ...POINT_LAYERS];

/** Filter `layers` to those present in the style: `queryRenderedFeatures` throws on an unknown layer id. */
export function presentLayers(
  map: { getLayer(id: string): unknown },
  layers: readonly string[],
): string[] {
  return layers.filter((id) => map.getLayer(id));
}

/** The tap targets the style holds now: `queryRenderedFeatures` throws on an unknown layer id. */
export function presentTapLayers(map: { getLayer(id: string): unknown }): string[] {
  return presentLayers(map, TAP_TARGET_LAYERS);
}

const IS_SITE: ExpressionSpecification = ["==", ["get", "kind"], "site"];

/** The clustering of the event points source, which also holds the sites below
 *  `SITE_POINT_MAX_ZOOM`: a cluster counts its sites apart from its total. */
export const CLUSTER_SOURCE = {
  cluster: true,
  clusterMaxZoom: CLUSTER_MAX_ZOOM,
  clusterRadius: 50,
  clusterProperties: {
    sites: ["+", ["case", IS_SITE, 1, 0]],
  } satisfies Record<string, [unknown, unknown]>,
} as const;

export const POINT_COUNT: ExpressionSpecification = ["get", "point_count"];
export const SITE_COUNT: ExpressionSpecification = ["get", "sites"];
export const SITE_POINT_FILTER: ExpressionSpecification = ["all", ["!", ["has", "point_count"]], IS_SITE];

export const POINT_RADIUS = 6;
export const SELECTED_POINT_RADIUS = 7;
export const SELECTED_STROKE_WIDTH = 2;
export const CLUSTER_OPACITY = 0.85;

/** The halo around a selected marker: white on a dark basemap, a dark ring on a light one. */
export const SELECTED_STROKE: Record<Brightness, string> = { dark: "#ffffff", light: "#1a1a1a" };

/** `[from count, radius in px]` of a cluster's circle. */
const CLUSTER_TIERS: readonly (readonly [number, number])[] = [
  [0, 12],
  [50, 16],
  [200, 20],
  [1000, 26],
  [5000, 34],
  [10000, 42],
];
/** `[from count, text size in px]` of a cluster's count. */
const COUNT_TIERS: readonly (readonly [number, number])[] = [
  [0, 11],
  [1000, 13],
  [10000, 15],
];

function step<T>(input: ExpressionSpecification, tiers: readonly (readonly [number, T])[]): ExpressionSpecification {
  const [[, first], ...rest] = tiers;
  return ["step", input, first, ...rest.flat()] as unknown as ExpressionSpecification;
}

export function clusterRadius(count: ExpressionSpecification): ExpressionSpecification {
  return step(count, CLUSTER_TIERS);
}

export function clusterColor(
  marker: ReturnType<typeof paletteMapColors>,
  count: ExpressionSpecification,
): ExpressionSpecification {
  return ["step", count, marker.base, 1000, marker.rampMid, 10000, marker.rampHigh];
}

export const CLUSTER_COUNT_COLOR = "#ffffff";

/** A count as supercluster abbreviates `point_count`: 1.2k from 1000, 12k from 10000. */
export function abbreviatedCount(count: ExpressionSpecification): ExpressionSpecification {
  return [
    "case",
    [">=", count, 10000],
    ["concat", ["to-string", ["round", ["/", count, 1000]]], "k"],
    [">=", count, 1000],
    ["concat", ["to-string", ["/", ["round", ["/", count, 100]], 10]], "k"],
    ["to-string", count],
  ];
}

export function clusterCountLayout(count: ExpressionSpecification) {
  return {
    "text-field": abbreviatedCount(count),
    "text-font": ["Montserrat Medium"],
    "text-size": step(count, COUNT_TIERS),
    // Skip symbol placement and its collision fade: a count must appear and vanish with its marker.
    "text-allow-overlap": true,
    "text-ignore-placement": true,
  } satisfies SymbolLayerSpecification["layout"];
}

/** The ring around a cluster that holds a site: its gap from the circle and its width, in px. */
export const SITE_RING_GAP_PX = 3;
export const SITE_RING_WIDTH_PX = 2;
/** The fill opacity of a zone and of a lone site's ring. */
export const SITE_ZONE_FILL_OPACITY = 0.12;
/** The radius of a lone site's ring, in px. */
export const SITE_RING_RADIUS_PX = 7;
