"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type {
  ExpressionSpecification,
  FilterSpecification,
  GeoJSONSource,
  Map as MapLibreMap,
  MapLayerMouseEvent,
  MapMouseEvent,
} from "maplibre-gl";
import type { Feature, FeatureCollection, Point } from "geojson";

import { eventItem } from "@/components/items";
import { Item } from "@/components/ui/Item";
import { PageLoading } from "@/components/ui/PageShell";
import { apiFetch } from "@/lib/api";
import { paletteMapColors, usePalette } from "@/lib/palette";
import { isCoarsePointer } from "@/lib/pointer";
import { boundsContain, padBounds, type MapBounds } from "@/lib/viewport";
import type { EventDetail, MapPoint } from "@/types";
import type { Brightness } from "./basemap";
import {
  buildClusterIndex,
  clusterLevel,
  latitudeShift,
  levelTransition,
  type ClusterFeature,
  type ClusterIndex,
  type ClusterLevel,
} from "./clusterIndex";
import {
  CLUSTER_COUNT_COLOR,
  CLUSTER_COUNT_LAYER,
  CLUSTER_LAYER,
  CLUSTER_MAX_ZOOM,
  CLUSTER_OPACITY,
  DIMMED_OPACITY,
  POINT_COUNT,
  POINT_LAYER,
  POINT_LAYERS,
  POINT_RADIUS,
  SELECTED_POINT_LAYER,
  SELECTED_POINT_RADIUS,
  SELECTED_STROKE,
  SELECTED_STROKE_WIDTH,
  SITE_COUNT,
  SITE_POINT_FILTER,
  SITE_POINT_LAYER,
  SITE_POINT_MAX_ZOOM,
  SITE_RING_GAP_PX,
  SITE_RING_LAYER,
  SITE_RING_RADIUS_PX,
  SITE_RING_WIDTH_PX,
  SITE_ZONE_FILL_OPACITY,
  clusterColor,
  clusterCountLayout,
  clusterRadius,
  presentTapLayers,
  type MapSite,
} from "./layers";
import { MapPreviewCard } from "./MapPreviewCard";
import { useMapHoverIntent } from "./useMapHoverIntent";

const POINTS_SOURCE = "points";
// A cluster circle and the ring around it: a click on either belongs to the cluster.
const CLUSTER_LAYERS = [CLUSTER_LAYER, SITE_RING_LAYER];
// Hit slop (px) around a bare-canvas tap on coarse pointers so fingertips hit 6 to 12px circles.
const TAP_SLOP_PX = 12;
// The oldest entry is evicted past this size.
const PREVIEW_CACHE_MAX = 50;

// Crossfade band around the clustering ceiling, in clustering zoom (the map zoom plus
// `latitudeShift`). Raw points show from one integer level past the ceiling.
const POINTS_LEVEL = CLUSTER_MAX_ZOOM + 1;
const FADE_OUT_START = CLUSTER_MAX_ZOOM + 0.5;
const FADE_IN_END = CLUSTER_MAX_ZOOM + 1.25;
// The opacity at which a cluster hands off to what replaces it.
const HANDOFF_OPACITY = 0.35;
// A cluster click past the ceiling overshoots the band so revealed pins land at full opacity.
const CLUSTER_OVERSHOOT_LEVEL = CLUSTER_MAX_ZOOM + 1.3;
// Keeps a cluster click clear of the level boundary it aims at.
const LEVEL_EPSILON = 0.01;

// Up to this level the whole world clusters at once. Past it only the surroundings of the
// viewport do, so the map never receives every point.
const WORLD_LEVEL_MAX = 7;
const WORLD_BBOX: [number, number, number, number] = [-180, -90, 180, 90];

// How long the clusters take to split or gather when the level changes.
const LEVEL_TRANSITION_MS = 300;
const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";
// The opacity `levelTransition` gives a feature and its count while the level changes; 1 at rest.
const FADE: ExpressionSpecification = ["coalesce", ["get", "fade"], 1];
const COUNT_OPACITY: ExpressionSpecification = ["coalesce", ["get", "count_opacity"], 1];
const faded = (opacity: number | ExpressionSpecification): ExpressionSpecification => ["*", opacity, FADE];

/** What the clusters on the map are computed for. */
interface ClusterView {
  level: number;
  /** The region clustered past `WORLD_LEVEL_MAX`; null for the whole world. */
  bounds: MapBounds | null;
}

function readClusterView(raw: MapLibreMap | undefined, previous: ClusterView | null): ClusterView {
  const zoom = raw?.getZoom?.();
  const lat = raw?.getCenter?.().lat;
  if (!raw || typeof zoom !== "number" || typeof lat !== "number") {
    return previous ?? { level: 0, bounds: null };
  }
  const level = clusterLevel(zoom, lat);
  let bounds: MapBounds | null = null;
  if (level > WORLD_LEVEL_MAX) {
    const b = raw.getBounds();
    const visible = { south: b.getSouth(), west: b.getWest(), north: b.getNorth(), east: b.getEast() };
    // A new level takes a region of its own: the one of a lower level holds far more points.
    bounds =
      previous?.bounds && previous.level === level && boundsContain(previous.bounds, visible)
        ? previous.bounds
        : padBounds(visible);
  }
  return previous && previous.level === level && previous.bounds === bounds
    ? previous
    : { level, bounds };
}

const SITE_RING_FILTER: FilterSpecification = ["all", ["has", "point_count"], [">", SITE_COUNT, 0]];
const CLUSTER_FILTER: FilterSpecification = ["all", ["has", "point_count"], [">", POINT_COUNT, 0]];
const SELECTED_POINT_FILTER: FilterSpecification = [
  "all",
  ["!", ["has", "point_count"]],
  ["!", ["==", ["get", "kind"], "site"]],
  ["==", ["get", "selected"], 1],
];
const UNSELECTED_POINT_FILTER: FilterSpecification = [
  "all",
  ["!", ["has", "point_count"]],
  ["!", ["==", ["get", "kind"], "site"]],
  ["==", ["get", "selected"], 0],
];

/** Named view over the compact MapPoint tuple from /events/points. */
function mapPointFields(p: MapPoint): {
  id: string;
  lat: number;
  lng: number;
  draft: 0 | 1;
} {
  const [id, lat, lng, , , draft] = p;
  return { id, lat, lng, draft };
}

/** A hovered pin: event id and pin center in map-container px. */
interface PreviewTarget {
  id: string;
  x: number;
  y: number;
}

/** Nearest projected Point feature to `point`; ties keep `queryRenderedFeatures` topmost order. */
function nearestFeature(
  features: readonly Feature[],
  point: { x: number; y: number },
  project: (coordinates: [number, number]) => { x: number; y: number },
): Feature | null {
  const points = features.filter((f) => f.geometry?.type === "Point");
  if (points.length === 0) return null;
  if (points.length === 1) return points[0];
  let best: Feature | null = null;
  let bestSquared = Infinity;
  for (const feature of points) {
    const [lng, lat] = (feature.geometry as GeoJSON.Point).coordinates;
    const { x, y } = project([lng, lat]);
    const squared = (x - point.x) ** 2 + (y - point.y) ** 2;
    if (squared < bestSquared) {
      bestSquared = squared;
      best = feature;
    }
  }
  return best;
}

function ClusterInteractions({
  onPointClick,
  onPinHover,
  expansionLevel,
  resetKey,
}: {
  onPointClick?: (id: string) => void;
  onPinHover: (target: PreviewTarget | null) => void;
  /** The clustering level at which a cluster splits. */
  expansionLevel: (clusterId: number) => number;
  resetKey: unknown;
}) {
  const { current: map } = useMap();
  const expansionLevelRef = useRef(expansionLevel);
  useEffect(() => {
    expansionLevelRef.current = expansionLevel;
  }, [expansionLevel]);

  // Last pin the layer mousemove armed a preview for. Reset on points swap so re-hovering arms again.
  const hoveredPinIdRef = useRef<string | null>(null);
  // Set when a layer handler took this click; the canvas tap re-test runs only on bare canvas.
  const handledRef = useRef(false);

  useEffect(() => {
    hoveredPinIdRef.current = null;
  }, [resetKey]);

  useEffect(() => {
    if (!map) return;

    // Shared by the layer click and the slop re-test, so it raises no flag: only a click a layer took may set it.
    const clickCluster = (feature: Feature | undefined) => {
      if (!feature || feature.geometry.type !== "Point") return;
      const coordinates = feature.geometry.coordinates as [number, number];
      const clusterId = feature.properties?.cluster_id as number | undefined;
      if (clusterId === undefined) return;

      try {
        const level = expansionLevelRef.current(clusterId);
        // A cluster splitting only at the ceiling lands on the crossfade low point: overshoot past the band.
        const target = level > CLUSTER_MAX_ZOOM ? CLUSTER_OVERSHOOT_LEVEL : level + LEVEL_EPSILON;
        map.easeTo({ center: coordinates, zoom: target - latitudeShift(coordinates[1]) });
      } catch {
        // The clusters were rebuilt since this one was drawn.
        map.easeTo({ center: coordinates, zoom: map.getZoom() + 2 });
      }
    };
    const handleClusterClick = (e: MapLayerMouseEvent) => {
      handledRef.current = true;
      clickCluster(e.features?.[0]);
    };

    const clickPoint = (feature: Feature | undefined) => {
      const id = feature?.properties?.id;
      // An empty id is a pin whose id is still loading: it takes no click and no preview.
      if (typeof id !== "string" || id === "") return;
      // The latch must follow the parent's preview clear, or re-hovering the same pin hits the equality no-op.
      hoveredPinIdRef.current = null;
      onPointClick?.(id);
    };
    const handlePointClick = (e: MapLayerMouseEvent) => {
      handledRef.current = true;
      clickPoint(e.features?.[0]);
    };

    // Resolved on first use: the `<Layer>` children add them from effects that run after this one.
    let tapLayers: string[] = [];
    const layersForTap = () => {
      if (tapLayers.length === 0) tapLayers = presentTapLayers(map);
      return tapLayers;
    };

    // A finger that misses every pin: re-test over a TAP_SLOP_PX box and take the nearest feature.
    // Coarse pointers only, and only when no layer handler took the click.
    const handleCanvasTap = (e: MapMouseEvent) => {
      // Read and clear first so the flag is down on every exit path; a stale value would swallow the
      // next canvas tap. Only the two layer click handlers raise it.
      const handled = handledRef.current;
      handledRef.current = false;
      if (handled) return;
      const layers = layersForTap();
      if (layers.length === 0) return;
      const { x, y } = e.point;
      const box: [[number, number], [number, number]] = [
        [x - TAP_SLOP_PX, y - TAP_SLOP_PX],
        [x + TAP_SLOP_PX, y + TAP_SLOP_PX],
      ];
      const target = nearestFeature(
        map.queryRenderedFeatures(box, { layers }),
        e.point,
        (coordinates) => map.project(coordinates),
      );
      if (!target) return;
      if (target.properties?.cluster_id !== undefined) {
        clickCluster(target);
        return;
      }
      clickPoint(target);
    };

    const clearPinHover = () => {
      if (hoveredPinIdRef.current !== null) {
        hoveredPinIdRef.current = null;
        onPinHover(null);
      }
    };
    const handlePointMove = (e: MapLayerMouseEvent) => {
      // A preview armed mid-move would anchor to a stale position.
      if (map.isMoving()) {
        clearPinHover();
        return;
      }
      const feature = e.features?.[0];
      const id = feature?.properties?.id;
      if (typeof id !== "string" || id === "" || feature?.geometry?.type !== "Point") {
        clearPinHover();
        return;
      }
      if (id === hoveredPinIdRef.current) return;
      hoveredPinIdRef.current = id;
      const [lng, lat] = feature.geometry.coordinates;
      const px = map.project([lng, lat]);
      onPinHover({ id, x: px.x, y: px.y });
    };

    const pointerOn = () => {
      map.getCanvas().style.cursor = "pointer";
    };
    const pointerOff = () => {
      map.getCanvas().style.cursor = "";
    };

    const layerHandlers: [
      "click" | "mouseenter" | "mousemove" | "mouseleave",
      string[],
      (e: MapLayerMouseEvent) => void,
    ][] = [
      ["click", CLUSTER_LAYERS, handleClusterClick],
      ["click", POINT_LAYERS, handlePointClick],
      ["mousemove", POINT_LAYERS, handlePointMove],
      ["mouseleave", POINT_LAYERS, clearPinHover],
      ["mouseenter", CLUSTER_LAYERS, pointerOn],
      ["mouseleave", CLUSTER_LAYERS, pointerOff],
      ["mouseenter", POINT_LAYERS, pointerOn],
      ["mouseleave", POINT_LAYERS, pointerOff],
    ];
    for (const [type, layers, handler] of layerHandlers) map.on(type, layers, handler);
    map.on("movestart", clearPinHover);
    // Registered last so every layer click handler runs first and can report it took the tap.
    if (isCoarsePointer()) map.on("click", handleCanvasTap);

    return () => {
      for (const [type, layers, handler] of layerHandlers) map.off(type, layers, handler);
      map.off("movestart", clearPinHover);
      map.off("click", handleCanvasTap);
    };
  }, [map, onPointClick, onPinHover]);

  return null;
}

/** Hover preview for map pins, on `MapPreviewCard`. */
function PinPreviewCard({
  entry,
  error,
  x,
  y,
}: {
  /** Undefined while the lazy detail fetch is in flight. */
  entry?: EventDetail;
  /** True when the detail fetch failed: terse fallback, no eternal spinner. */
  error?: boolean;
  x: number;
  y: number;
}) {
  return (
    <MapPreviewCard x={x} y={y}>
      {entry ? (
        <Item
          variant="compact"
          {...eventItem({ ...entry, media: entry.thumbnail })}
          href={undefined}
        />
      ) : error ? (
        <p className="text-xs text-neutral-500">Preview unavailable</p>
      ) : (
        <PageLoading variant="compact" />
      )}
    </MapPreviewCard>
  );
}

/** Clustered event and low-zoom site pins, and lazy pin hover previews. */
export function EventClusterLayers({
  points,
  sites,
  selectedId,
  selectedSiteId,
  dimmedIds,
  onPointClick,
  pinPreview = true,
  brightness,
  initialZoom,
}: {
  points: MapPoint[];
  sites?: readonly MapSite[];
  selectedId?: string | null;
  selectedSiteId?: string | null;
  dimmedIds?: ReadonlySet<string>;
  onPointClick?: (id: string) => void;
  pinPreview?: boolean;
  brightness: Brightness;
  initialZoom?: number;
}) {
  const { current: map } = useMap();
  const marker = paletteMapColors(usePalette());
  const DRAFT = marker.draft;
  const selectedStroke = SELECTED_STROKE[brightness];

  // The ceiling crossfade dip applies only while a zoom is in flight; a static ramp would dim
  // layers that come to rest inside the band. Holds the `latitudeShift` of that zoom, null at rest.
  const [fadeShift, setFadeShift] = useState<number | null>(null);
  const [view, setView] = useState<ClusterView>(() => readClusterView(map?.getMap(), null));
  // From `SITE_POINT_MAX_ZOOM` sites leave the clusters, so the zones stand for them and the
  // clusters count only events.
  const [sitePointsShown, setSitePointsShown] = useState(
    () => (initialZoom ?? 5) < SITE_POINT_MAX_ZOOM,
  );

  useEffect(() => {
    if (!map) return;
    const raw = map.getMap();
    const syncZoom = () => {
      const z = raw.getZoom?.();
      if (typeof z === "number") setSitePointsShown(z < SITE_POINT_MAX_ZOOM);
    };
    const syncView = () => setView((previous) => readClusterView(raw, previous));
    const onZoomStart = () => setFadeShift(latitudeShift(raw.getCenter().lat));
    const onZoomEnd = () => {
      setFadeShift(null);
      syncZoom();
    };
    syncZoom();
    syncView();
    raw.on("zoomstart", onZoomStart);
    raw.on("zoom", syncZoom);
    raw.on("zoomend", onZoomEnd);
    raw.on("move", syncView);
    return () => {
      raw.off("zoomstart", onZoomStart);
      raw.off("zoom", syncZoom);
      raw.off("zoomend", onZoomEnd);
      raw.off("move", syncView);
    };
  }, [map]);

  // The events cluster with the sites below `SITE_POINT_MAX_ZOOM` and without them from it. Each
  // index is built on first use and kept, so crossing that zoom again builds nothing.
  const indexes = useMemo(() => {
    const eventFeatures: Feature<Point>[] = points.map((p) => {
      const { id, lat, lng, draft } = mapPointFields(p);
      return {
        type: "Feature",
        // `draft` is 1 for a machine detection: painted amber.
        properties: { id, draft },
        geometry: {
          type: "Point",
          coordinates: [lng, lat],
        },
      };
    });
    const siteFeatures: Feature<Point>[] = (sites ?? []).map((site) => ({
      type: "Feature",
      properties: { id: site.id, kind: "site" },
      geometry: { type: "Point", coordinates: [site.centroid.lng, site.centroid.lat] },
    }));
    let events: ClusterIndex | undefined;
    let withSites: ClusterIndex | undefined;
    const eventsIndex = () => (events ??= buildClusterIndex(eventFeatures));
    return {
      events: eventsIndex,
      withSites: () =>
        siteFeatures.length === 0
          ? eventsIndex()
          : (withSites ??= buildClusterIndex([...eventFeatures, ...siteFeatures])),
    };
  }, [points, sites]);
  const index = sitePointsShown ? indexes.withSites() : indexes.events();

  const [animated] = useState(
    () => typeof window !== "undefined" && !window.matchMedia?.(REDUCED_MOTION).matches,
  );

  const level = useMemo<ClusterLevel>(() => {
    const bbox: [number, number, number, number] = view.bounds
      ? [view.bounds.west, view.bounds.south, view.bounds.east, view.bounds.north]
      : WORLD_BBOX;
    return { index, level: view.level, features: index.getClusters(bbox, view.level) };
  }, [index, view]);

  // What the source holds: `from` until a change of level has played, then `to`. Any other change
  // (a filter, a pan past `WORLD_LEVEL_MAX`) shows at once. A level that changes again mid-way
  // starts from the level it was heading to.
  const [shown, setShown] = useState({ from: level, to: level });
  let current = shown;
  if (shown.to !== level) {
    const moves = animated && shown.to.index === level.index && shown.to.level !== level.level;
    current = { from: moves ? shown.to : level, to: level };
    setShown(current);
  }

  // The selection and the dimming ride on the few features the map receives, so neither
  // rebuilds the index. Always written so the paint expressions read properties that exist.
  const decorate = useCallback(
    (feature: ClusterFeature): Feature => {
      if ("cluster" in feature.properties) return feature;
      const properties: Record<string, unknown> = feature.properties;
      const picked = properties.kind === "site" ? selectedSiteId : selectedId;
      return {
        ...feature,
        properties: {
          ...properties,
          selected: properties.id === picked ? 1 : 0,
          // 1 for a step already walked past (paint takes it to `DIMMED_OPACITY`).
          dimmed: dimmedIds?.has(properties.id as string) ? 1 : 0,
        },
      };
    },
    [selectedId, selectedSiteId, dimmedIds],
  );

  const geojson = useMemo<FeatureCollection>(
    () => ({ type: "FeatureCollection", features: current.from.features.map(decorate) }),
    [current.from, decorate],
  );

  useEffect(() => {
    const { from, to } = shown;
    if (!map || from === to) return;
    const source = map.getMap().getSource<GeoJSONSource>(POINTS_SOURCE);
    const frame = levelTransition(from, to);
    const start = performance.now();
    let handle = requestAnimationFrame(function tick(now) {
      const t = Math.min(1, (now - start) / LEVEL_TRANSITION_MS);
      if (source && t < 1) {
        source.setData({ type: "FeatureCollection", features: frame(t).map(decorate) });
        handle = requestAnimationFrame(tick);
      } else {
        setShown((latest) => (latest.to === to ? { from: to, to } : latest));
      }
    });
    return () => cancelAnimationFrame(handle);
  }, [map, shown, decorate]);

  const expansionLevel = useCallback(
    (clusterId: number) => index.getClusterExpansionZoom(clusterId),
    [index],
  );

  const [previewEntry, setPreviewEntry] = useState<EventDetail | null>(null);
  const [previewError, setPreviewError] = useState(false);
  const previewIdRef = useRef<string | null>(null);
  const detailCacheRef = useRef<
    globalThis.Map<string, EventDetail | Promise<EventDetail>>
  >(new globalThis.Map());

  const { hover: preview, setHover: hoverPin } = useMapHoverIntent<PreviewTarget>({
    enabled: pinPreview,
    resetKey: index,
    onTargetChange: (target) => {
      previewIdRef.current = target?.id ?? null;
      setPreviewError(false);
      const cached = target ? detailCacheRef.current.get(target.id) : undefined;
      setPreviewEntry(cached instanceof Promise ? null : cached ?? null);
    },
    onIntent: (target) => {
      const cache = detailCacheRef.current;
      let entry = cache.get(target.id);
      if (entry === undefined) {
        const promise = apiFetch<EventDetail>(`/events/${target.id}`);
        entry = promise;
        cache.set(target.id, promise);
        promise
          .then((detail) => {
            if (cache.get(target.id) === promise) cache.set(target.id, detail);
          })
          .catch(() => {
            // A failed fetch never caches: the next hover retries.
            if (cache.get(target.id) === promise) cache.delete(target.id);
          });
        if (cache.size > PREVIEW_CACHE_MAX) {
          const oldest = cache.keys().next().value;
          if (oldest !== undefined) cache.delete(oldest);
        }
      } else {
        // LRU touch: re-insert so the eviction order tracks recency.
        cache.delete(target.id);
        cache.set(target.id, entry);
      }
      if (entry instanceof Promise) {
        entry
          .then((detail) => {
            if (previewIdRef.current === target.id) setPreviewEntry(detail);
          })
          .catch(() => {
            if (previewIdRef.current === target.id) setPreviewError(true);
          });
      } else {
        setPreviewEntry(entry);
      }
    },
  });

  const handlePinClick = useCallback(
    (id: string) => {
      // Opening the side panel likely precedes an edit: drop the cached preview so the next hover refetches.
      detailCacheRef.current.delete(id);
      hoverPin(null);
      onPointClick?.(id);
    },
    [hoverPin, onPointClick],
  );

  // A walked-past pin loses strength only. Applied per opacity value because a `zoom` expression is
  // legal only as input of a top-level `step`/`interpolate`: the crossfade stays outside and this
  // rides each stop. No-op where nothing is dimmed.
  const withDim = (opacity: number): number | ExpressionSpecification =>
    dimmedIds === undefined
      ? opacity
      : ["case", ["==", ["get", "dimmed"], 1], DIMMED_OPACITY, opacity];

  // `stops` pairs a clustering zoom with an opacity; the map reads them in its own zoom.
  const crossfade = (
    full: number | ExpressionSpecification,
    stops: [number, number | ExpressionSpecification][],
  ): number | ExpressionSpecification =>
    fadeShift === null
      ? full
      : ([
          "interpolate",
          ["linear"],
          ["zoom"],
          ...stops.flatMap(([level, opacity]) => [level - fadeShift, opacity]),
        ] as unknown as ExpressionSpecification);
  // `factor` rides each stop, like `withDim`.
  const fadeOut = (full: number, factor: ExpressionSpecification) =>
    crossfade(["*", full, factor], [
      [FADE_OUT_START, ["*", full, factor]],
      [POINTS_LEVEL, ["*", HANDOFF_OPACITY, factor]],
    ]);

  return (
    <>
      <ClusterInteractions
        onPointClick={handlePinClick}
        onPinHover={hoverPin}
        expansionLevel={expansionLevel}
        resetKey={index}
      />

      <Source id={POINTS_SOURCE} type="geojson" data={geojson}>
        {/* A lone site: a ring of one size, until its zone takes over at `SITE_POINT_MAX_ZOOM`. */}
        <Layer
          id={SITE_POINT_LAYER}
          type="circle"
          maxzoom={SITE_POINT_MAX_ZOOM}
          filter={SITE_POINT_FILTER}
          paint={{
            "circle-radius": SITE_RING_RADIUS_PX,
            "circle-color": marker.base,
            "circle-opacity": SITE_ZONE_FILL_OPACITY,
            "circle-stroke-color": ["case", ["==", ["get", "selected"], 1], selectedStroke, marker.base],
            "circle-stroke-width": ["case", ["==", ["get", "selected"], 1], SELECTED_STROKE_WIDTH, SITE_RING_WIDTH_PX],
          }}
        />

        {/* A cluster that holds a site: a hollow ring outside its circle. */}
        <Layer
          id={SITE_RING_LAYER}
          type="circle"
          maxzoom={SITE_POINT_MAX_ZOOM}
          filter={SITE_RING_FILTER}
          paint={{
            "circle-radius": ["+", clusterRadius(POINT_COUNT), SITE_RING_GAP_PX],
            "circle-opacity": 0,
            "circle-stroke-color": marker.base,
            "circle-stroke-opacity": FADE,
            "circle-stroke-width": SITE_RING_WIDTH_PX,
          }}
        />

        <Layer
          id={CLUSTER_LAYER}
          type="circle"
          filter={CLUSTER_FILTER}
          paint={{
            "circle-color": clusterColor(marker, POINT_COUNT),
            "circle-opacity": fadeOut(CLUSTER_OPACITY, FADE),
            "circle-radius": clusterRadius(POINT_COUNT),
          }}
        />

        <Layer
          id={CLUSTER_COUNT_LAYER}
          type="symbol"
          filter={CLUSTER_FILTER}
          layout={clusterCountLayout(POINT_COUNT)}
          paint={{
            "text-color": CLUSTER_COUNT_COLOR,
            "text-opacity": fadeOut(1, COUNT_OPACITY),
          }}
        />

        <Layer
          id={POINT_LAYER}
          type="circle"
          filter={UNSELECTED_POINT_FILTER}
          paint={{
            "circle-radius": POINT_RADIUS,
            "circle-color": ["case", ["==", ["get", "draft"], 1], DRAFT, marker.base],
            "circle-stroke-color": ["case", ["==", ["get", "draft"], 1], DRAFT, marker.base],
            "circle-stroke-width": 1,
            "circle-stroke-opacity": FADE,
            "circle-opacity": crossfade(faded(withDim(1)), [
              [POINTS_LEVEL - 0.01, faded(withDim(1))],
              [POINTS_LEVEL, faded(withDim(HANDOFF_OPACITY))],
              [FADE_IN_END, faded(withDim(1))],
            ]),
          }}
        />

        <Layer
          id={SELECTED_POINT_LAYER}
          type="circle"
          filter={SELECTED_POINT_FILTER}
          paint={{
            "circle-radius": SELECTED_POINT_RADIUS,
            "circle-color": ["case", ["==", ["get", "draft"], 1], DRAFT, marker.base],
            "circle-stroke-color": selectedStroke,
            "circle-stroke-width": SELECTED_STROKE_WIDTH,
            "circle-stroke-opacity": FADE,
            "circle-opacity": FADE,
          }}
        />
      </Source>

      {preview && (
        <PinPreviewCard
          entry={previewEntry ?? undefined}
          error={previewError}
          x={preview.x}
          y={preview.y}
        />
      )}
    </>
  );
}
