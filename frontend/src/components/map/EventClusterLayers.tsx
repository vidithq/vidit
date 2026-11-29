"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type {
  ExpressionSpecification,
  FilterSpecification,
  GeoJSONSource,
  MapLayerMouseEvent,
  MapMouseEvent,
} from "maplibre-gl";
import type { Feature, FeatureCollection } from "geojson";

import { eventItem } from "@/components/items";
import { Item } from "@/components/ui/Item";
import { PageLoading } from "@/components/ui/PageShell";
import { apiFetch } from "@/lib/api";
import { paletteMapColors, usePalette } from "@/lib/palette";
import { isCoarsePointer } from "@/lib/pointer";
import type { EventDetail, MapPoint } from "@/types";
import type { Brightness } from "./basemap";
import {
  CLUSTER_COUNT_COLOR,
  CLUSTER_COUNT_LAYER,
  CLUSTER_LAYER,
  CLUSTER_MAX_ZOOM,
  CLUSTER_OPACITY,
  CLUSTER_SOURCE,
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

// Crossfade band around the clustering ceiling, derived from CLUSTER_MAX_ZOOM.
// Supercluster serves raw points from one integer zoom past it.
const POINTS_ZOOM = CLUSTER_MAX_ZOOM + 1;
const FADE_OUT_START = CLUSTER_MAX_ZOOM + 0.5;
const FADE_IN_END = CLUSTER_MAX_ZOOM + 1.25;
// The opacity at which a cluster hands off to what replaces it.
const HANDOFF_OPACITY = 0.35;
// A cluster click past the ceiling overshoots the band so revealed pins land at full opacity.
const CLUSTER_OVERSHOOT_ZOOM = CLUSTER_MAX_ZOOM + 1.3;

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
  detected: 0 | 1;
} {
  const [id, lat, lng, , , detected] = p;
  return { id, lat, lng, detected };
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
  resetKey,
}: {
  onPointClick?: (id: string) => void;
  onPinHover: (target: PreviewTarget | null) => void;
  resetKey: unknown;
}) {
  const { current: map } = useMap();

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
    const clickCluster = async (feature: Feature | undefined) => {
      if (!feature || feature.geometry.type !== "Point") return;
      const coordinates = feature.geometry.coordinates as [number, number];
      const clusterId = feature.properties?.cluster_id as number | undefined;
      if (clusterId === undefined) return;

      try {
        const source = map.getSource(POINTS_SOURCE) as GeoJSONSource | undefined;
        if (!source) throw new Error("points source missing");
        const zoom = await source.getClusterExpansionZoom(clusterId);
        // A cluster splitting only at the ceiling lands on the crossfade low point: overshoot past the band.
        map.easeTo({
          center: coordinates,
          zoom: zoom > CLUSTER_MAX_ZOOM ? CLUSTER_OVERSHOOT_ZOOM : zoom,
        });
      } catch {
        map.easeTo({ center: coordinates, zoom: map.getZoom() + 2 });
      }
    };
    const handleClusterClick = (e: MapLayerMouseEvent) => {
      handledRef.current = true;
      void clickCluster(e.features?.[0]);
    };

    const clickPoint = (feature: Feature | undefined) => {
      const id = feature?.properties?.id;
      if (typeof id !== "string") return;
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
        void clickCluster(target);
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
      if (typeof id !== "string" || feature?.geometry?.type !== "Point") {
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
  const DETECTED = marker.detected;
  const selectedStroke = SELECTED_STROKE[brightness];

  // The ceiling crossfade dip applies only while a zoom is in flight; a static ramp would dim
  // layers that come to rest inside the band.
  const [zoomInFlight, setZoomInFlight] = useState(false);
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
    const onZoomStart = () => setZoomInFlight(true);
    const onZoomEnd = () => {
      setZoomInFlight(false);
      syncZoom();
    };
    syncZoom();
    raw.on("zoomstart", onZoomStart);
    raw.on("zoom", syncZoom);
    raw.on("zoomend", onZoomEnd);
    return () => {
      raw.off("zoomstart", onZoomStart);
      raw.off("zoom", syncZoom);
      raw.off("zoomend", onZoomEnd);
    };
  }, [map]);

  const geojson = useMemo<FeatureCollection>(() => {
    const features: Feature[] = points.map((p) => {
      const { id, lat, lng, detected } = mapPointFields(p);
      return {
        type: "Feature",
        properties: {
          id,
          selected: id === selectedId ? 1 : 0,
          // 1 for a step already walked past (paint takes it to `DIMMED_OPACITY`). Always written so the
          // expression reads a property that exists on every feature.
          dimmed: dimmedIds?.has(id) ? 1 : 0,
          // 1 for a machine detection: painted amber.
          detected,
        },
        geometry: {
          type: "Point",
          coordinates: [lng, lat],
        },
      };
    });
    if (sitePointsShown) {
      for (const site of sites ?? []) {
        features.push({
          type: "Feature",
          properties: {
            id: site.id,
            kind: "site",
            selected: site.id === selectedSiteId ? 1 : 0,
          },
          geometry: { type: "Point", coordinates: [site.centroid.lng, site.centroid.lat] },
        });
      }
    }
    return { type: "FeatureCollection", features };
  }, [points, selectedId, dimmedIds, sites, selectedSiteId, sitePointsShown]);

  const [previewEntry, setPreviewEntry] = useState<EventDetail | null>(null);
  const [previewError, setPreviewError] = useState(false);
  const previewIdRef = useRef<string | null>(null);
  const detailCacheRef = useRef<
    globalThis.Map<string, EventDetail | Promise<EventDetail>>
  >(new globalThis.Map());

  const { hover: preview, setHover: hoverPin } = useMapHoverIntent<PreviewTarget>({
    enabled: pinPreview,
    resetKey: geojson,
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

  const crossfade = (
    full: number | ExpressionSpecification,
    stops: (number | ExpressionSpecification)[],
  ): number | ExpressionSpecification =>
    zoomInFlight
      ? (["interpolate", ["linear"], ["zoom"], ...stops] as unknown as ExpressionSpecification)
      : full;
  const fadeOut = (full: number) => crossfade(full, [FADE_OUT_START, full, POINTS_ZOOM, HANDOFF_OPACITY]);

  return (
    <>
      <ClusterInteractions
        onPointClick={handlePinClick}
        onPinHover={hoverPin}
        resetKey={geojson}
      />

      <Source
        id={POINTS_SOURCE}
        type="geojson"
        data={geojson}
        {...CLUSTER_SOURCE}
      >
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
            "circle-stroke-width": SITE_RING_WIDTH_PX,
          }}
        />

        <Layer
          id={CLUSTER_LAYER}
          type="circle"
          filter={CLUSTER_FILTER}
          paint={{
            "circle-color": clusterColor(marker, POINT_COUNT),
            "circle-opacity": fadeOut(CLUSTER_OPACITY),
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
            "text-opacity": fadeOut(1),
          }}
        />

        <Layer
          id={POINT_LAYER}
          type="circle"
          filter={UNSELECTED_POINT_FILTER}
          paint={{
            "circle-radius": POINT_RADIUS,
            "circle-color": ["case", ["==", ["get", "detected"], 1], DETECTED, marker.base],
            "circle-stroke-color": ["case", ["==", ["get", "detected"], 1], DETECTED, marker.base],
            "circle-stroke-width": 1,
            "circle-opacity": crossfade(withDim(1), [
              POINTS_ZOOM - 0.01, withDim(1),
              POINTS_ZOOM, withDim(HANDOFF_OPACITY),
              FADE_IN_END, withDim(1),
            ]),
          }}
        />

        <Layer
          id={SELECTED_POINT_LAYER}
          type="circle"
          filter={SELECTED_POINT_FILTER}
          paint={{
            "circle-radius": SELECTED_POINT_RADIUS,
            "circle-color": ["case", ["==", ["get", "detected"], 1], DETECTED, marker.base],
            "circle-stroke-color": selectedStroke,
            "circle-stroke-width": SELECTED_STROKE_WIDTH,
            "circle-opacity": 1,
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
