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
import { usePalette } from "@/hooks/usePalette";
import { apiFetch } from "@/lib/api";
import { paletteMapColors } from "@/lib/palette";
import { isCoarsePointer } from "@/lib/pointer";
import type { EventDetail, MapPoint } from "@/types";
import type { Brightness } from "./basemap";
import {
  CLUSTER_COUNT_COLOR,
  CLUSTER_COUNT_LAYER,
  CLUSTER_LAYER,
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
  STACK_COUNT_LAYER,
  STACK_LAYER,
  clusterColor,
  clusterCountLayout,
  clusterRadius,
  presentTapLayers,
  type MapSite,
} from "./layers";
import { MapPreviewCard } from "./MapPreviewCard";
import {
  CLUSTER_MAX_ZOOM,
  SPIDER_MAX_DOTS,
  TAP_SLOP_PX,
  groupStacks,
  isCoincidentStack,
  nearestFeature,
  ringOffsets,
  ringRadius,
} from "./stack";
import { useMapHoverIntent } from "./useMapHoverIntent";

const POINTS_SOURCE = "points";
// A cluster circle and the ring around it: a click or a hover on either is the cluster's.
const CLUSTER_LAYERS = [CLUSTER_LAYER, SITE_RING_LAYER];

// Hover ring: dot geometry and the grace margin (px) the pointer may roam before it collapses.
const SPIDER_DOT_PX = 12;
const SPIDER_GRACE_PX = 18;
// The CSS transition runs 150 ms; 10 ms of slack so the ring unmounts after the dots land.
const SPIDER_MERGE_MS = 160;
// The oldest entry is evicted past this size.
const PREVIEW_CACHE_MAX = 50;

// Crossfade band around the clustering ceiling, derived from CLUSTER_MAX_ZOOM.
// Supercluster serves raw points from one integer zoom past it.
const POINTS_ZOOM = CLUSTER_MAX_ZOOM + 1;
const FADE_OUT_START = CLUSTER_MAX_ZOOM + 0.5;
const FADE_IN_END = CLUSTER_MAX_ZOOM + 1.25;
// The opacity at which a cluster hands off to what replaces it.
const HANDOFF_OPACITY = 0.35;
const STACK_COUNT: ExpressionSpecification = ["get", "stack_count"];
// A cluster click past the ceiling overshoots the band so revealed pins land at full opacity.
const CLUSTER_OVERSHOOT_ZOOM = CLUSTER_MAX_ZOOM + 1.3;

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

interface SpiderPoint {
  id: string;
  detected: 0 | 1;
  lng: number;
  lat: number;
}

/** An open hover ring. `key` (sorted ids) keeps re-hovering the same stack from resetting it;
 * `clusterId` is set for an unexpandable cluster so its circle hides while the ring is out. */
interface SpiderStack {
  key: string;
  center: { x: number; y: number };
  points: SpiderPoint[];
  clusterId: number | null;
}

/** A hovered pin: event id and pin center in map-container px. */
interface PreviewTarget {
  id: string;
  x: number;
  y: number;
}

function toSpiderPoints(features: Feature[]): SpiderPoint[] {
  const points: SpiderPoint[] = [];
  const seen = new Set<string>();
  for (const feature of features) {
    const id = feature.properties?.id;
    if (typeof id !== "string" || seen.has(id)) continue;
    if (feature.geometry?.type !== "Point") continue;
    seen.add(id);
    const [lng, lat] = feature.geometry.coordinates;
    points.push({
      id,
      detected: feature.properties?.detected === 1 ? 1 : 0,
      lng,
      lat,
    });
  }
  return points;
}

function stackKey(points: SpiderPoint[]): string {
  return points
    .map((p) => p.id)
    .sort()
    .join("|");
}

function StackInteractions({
  onPointClick,
  onSpiderOpen,
  onSpiderClose,
  onPinHover,
  spider,
}: {
  onPointClick?: (id: string) => void;
  onSpiderOpen: (stack: SpiderStack) => void;
  onSpiderClose: () => void;
  onPinHover: (target: PreviewTarget | null) => void;
  spider: SpiderStack | null;
}) {
  const { current: map } = useMap();

  // Last pin the layer mousemove armed a preview for. A ref so the spider-open effect can reset it.
  const hoveredPinIdRef = useRef<string | null>(null);

  // Set when a layer handler took this click; the canvas tap re-test runs only on bare canvas.
  const handledRef = useRef(false);

  useEffect(() => {
    if (!map) return;

    const openSpiderAt = (
      points: SpiderPoint[],
      coordinates: [number, number],
      clusterId: number | null,
    ) => {
      const center = map.project(coordinates);
      onSpiderOpen({ key: stackKey(points), center: { x: center.x, y: center.y }, points, clusterId });
    };

    // The unclustered stack badge carries its members inline (`stack_members` JSON); hover or tap opens the ring.
    const openFromStackFeature = (feature: Feature | undefined): boolean => {
      if (!feature || feature.geometry?.type !== "Point") return false;
      const raw = feature.properties?.stack_members;
      if (typeof raw !== "string") return false;
      let members: { id: string; detected: 0 | 1 }[];
      try {
        members = JSON.parse(raw);
      } catch {
        return false;
      }
      if (!Array.isArray(members) || members.length < 2) return false;
      const [lng, lat] = feature.geometry.coordinates;
      const points: SpiderPoint[] = members.map((m) => ({
        id: m.id,
        detected: m.detected === 1 ? 1 : 0,
        lng,
        lat,
      }));
      openSpiderAt(points, [lng, lat], null);
      return true;
    };

    // A cluster is a stack when it can never expand: supercluster reports an expansion zoom past
    // the ceiling and its leaves share one coordinate. Returns that zoom so the click path can
    // still ease into an ordinary cluster.
    const coincidentLeaves = async (
      clusterId: number,
    ): Promise<{ zoom: number; points: SpiderPoint[] | null }> => {
      const source = map.getSource(POINTS_SOURCE) as GeoJSONSource | undefined;
      if (!source) throw new Error("points source missing");
      const zoom = await source.getClusterExpansionZoom(clusterId);
      if (zoom <= CLUSTER_MAX_ZOOM) return { zoom, points: null };
      const leaves = await source.getClusterLeaves(clusterId, Infinity, 0);
      // A site never joins the ring: the zoom past the ceiling draws it as a zone.
      if (leaves.some((leaf) => leaf.properties?.kind === "site")) return { zoom, points: null };
      if (!isCoincidentStack(leaves)) return { zoom, points: null };
      const points = toSpiderPoints(leaves);
      return { zoom, points: points.length > 1 ? points : null };
    };

    // coincidentLeaves resolves async: the camera may have moved or the pointer left by then, and
    // the movestart close listener registers only after the ring opens. A generation counter,
    // bumped on enter, cluster mouseleave and movestart, invalidates a pending open.
    let clusterHoverGen = 0;
    const invalidateClusterHover = () => {
      clusterHoverGen++;
    };

    const handleClusterEnter = (e: MapLayerMouseEvent) => {
      // A ring opened mid-move would anchor to a stale position.
      if (map.isMoving()) return;
      const feature = e.features?.[0];
      if (!feature || feature.geometry.type !== "Point") return;
      const clusterId = feature.properties?.cluster_id as number | undefined;
      if (clusterId === undefined) return;
      const coordinates = feature.geometry.coordinates as [number, number];
      const gen = ++clusterHoverGen;
      coincidentLeaves(clusterId)
        .then(({ points }) => {
          if (gen !== clusterHoverGen || map.isMoving()) return;
          // Project only now: a move completed during resolution would misanchor the ring.
          if (points) openSpiderAt(points, coordinates, clusterId);
        })
        .catch(() => {});
    };

    // Shared by the layer click and the slop re-test, so it raises no flag: only a click a layer took may set it.
    const clickCluster = async (feature: Feature | undefined) => {
      if (!feature || feature.geometry.type !== "Point") return;
      const coordinates = feature.geometry.coordinates as [number, number];
      const clusterId = feature.properties?.cluster_id as number | undefined;
      if (clusterId === undefined) return;

      try {
        const { zoom, points } = await coincidentLeaves(clusterId);
        if (points) {
          openSpiderAt(points, coordinates, clusterId);
          return;
        }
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

    const handleStackEnter = (e: MapLayerMouseEvent) => {
      // A ring opened mid-move would anchor to a stale position.
      if (map.isMoving()) return;
      openFromStackFeature(e.features?.[0]);
    };

    const handleStackClick = (e: MapLayerMouseEvent) => {
      handledRef.current = true;
      openFromStackFeature(e.features?.[0]);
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
      // next canvas tap. Only the three layer click handlers raise it.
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
      // Same destinations as the layer handlers: a cluster zooms (or fans out), a stack fans out, a pin selects.
      if (target.properties?.cluster_id !== undefined) {
        void clickCluster(target);
        return;
      }
      if (openFromStackFeature(target)) return;
      clickPoint(target);
    };

    // Any single unclustered circle under the cursor anchors the preview; the id comparison keeps
    // it a no-op until the hovered pin changes.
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
      const points = toSpiderPoints(e.features ?? []);
      if (points.length !== 1) {
        // A stack under the cursor belongs to the ring, not the preview.
        clearPinHover();
        return;
      }
      const p = points[0];
      if (p.id === hoveredPinIdRef.current) return;
      hoveredPinIdRef.current = p.id;
      const px = map.project([p.lng, p.lat]);
      onPinHover({ id: p.id, x: px.x, y: px.y });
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
      ["mouseenter", CLUSTER_LAYERS, handleClusterEnter],
      ["click", [STACK_LAYER], handleStackClick],
      ["mouseenter", [STACK_LAYER], handleStackEnter],
      ["click", POINT_LAYERS, handlePointClick],
      ["mousemove", POINT_LAYERS, handlePointMove],
      ["mouseleave", POINT_LAYERS, clearPinHover],
      ["mouseleave", CLUSTER_LAYERS, invalidateClusterHover],
      ["mouseenter", CLUSTER_LAYERS, pointerOn],
      ["mouseleave", CLUSTER_LAYERS, pointerOff],
      ["mouseenter", [STACK_LAYER], pointerOn],
      ["mouseleave", [STACK_LAYER], pointerOff],
      ["mouseenter", POINT_LAYERS, pointerOn],
      ["mouseleave", POINT_LAYERS, pointerOff],
    ];
    for (const [type, layers, handler] of layerHandlers) map.on(type, layers, handler);
    map.on("movestart", clearPinHover);
    map.on("movestart", invalidateClusterHover);
    // Registered last so every layer click handler runs first and can report it took the tap.
    if (isCoarsePointer()) map.on("click", handleCanvasTap);

    return () => {
      for (const [type, layers, handler] of layerHandlers) map.off(type, layers, handler);
      map.off("movestart", clearPinHover);
      map.off("movestart", invalidateClusterHover);
      map.off("click", handleCanvasTap);
    };
  }, [map, onPointClick, onSpiderOpen, onPinHover]);

  // Opening a ring clears the parent's preview: reset the hover latch with it.
  useEffect(() => {
    if (spider) hoveredPinIdRef.current = null;
  }, [spider]);

  // Collapse the open ring when the map moves or the pointer leaves the grace zone. The overlay
  // swallows pointer events over its own square, so a canvas mousemove means outside it.
  useEffect(() => {
    if (!map || !spider) return;
    const radius =
      ringRadius(spider.points.length) + SPIDER_DOT_PX + SPIDER_GRACE_PX;
    const handleMove = (e: MapMouseEvent) => {
      const { x, y } = e.point;
      if (Math.hypot(x - spider.center.x, y - spider.center.y) > radius) {
        onSpiderClose();
      }
    };
    map.on("movestart", onSpiderClose);
    map.on("mousemove", handleMove);
    return () => {
      map.off("movestart", onSpiderClose);
      map.off("mousemove", handleMove);
    };
  }, [map, spider, onSpiderClose]);

  return null;
}

/** Hover preview for map pins (normal pins and ring dots), on `MapPreviewCard`. */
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

/** Fanned-out ring over a co-located stack: one hoverable, clickable DOM dot per event. The map
 * hides the stack while the ring is out; on close the dots return to the center (`collapsing`)
 * before the circle reappears. */
function SpiderRing({
  spider,
  selectedId,
  colors,
  collapsing,
  onSelect,
  onClose,
  onPinHover,
}: {
  spider: SpiderStack;
  selectedId?: string | null;
  colors: { base: string; detected: string; stroke: string };
  collapsing: boolean;
  onSelect: (id: string) => void;
  onClose: () => void;
  onPinHover: (target: PreviewTarget | null) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  // Two-frame mount so dots travel out instead of popping in; `collapsing` runs it back before
  // unmount. Remounts per stack (keyed on `spider.key`).
  useEffect(() => {
    const raf = requestAnimationFrame(() => setExpanded(true));
    return () => cancelAnimationFrame(raf);
  }, []);

  // A tap fires one compatibility `mousemove` and no pointer stays to travel, so none of the mouse
  // close paths fire. On a coarse pointer a tap off the ring closes it, on `pointerdown` so the
  // map handles the same tap underneath.
  useEffect(() => {
    if (!isCoarsePointer()) return;
    const handleOutside = (e: PointerEvent) => {
      const root = rootRef.current;
      if (root && e.target instanceof Node && root.contains(e.target)) return;
      onClose();
    };
    document.addEventListener("pointerdown", handleOutside);
    return () => document.removeEventListener("pointerdown", handleOutside);
  }, [onClose]);

  const out = expanded && !collapsing;
  const n = spider.points.length;
  // Past SPIDER_MAX_DOTS the last slot is a "+N" marker (the count badge carries the true total).
  const capped = n > SPIDER_MAX_DOTS;
  const shown = capped ? spider.points.slice(0, SPIDER_MAX_DOTS - 1) : spider.points;
  const slots = capped ? SPIDER_MAX_DOTS : n;
  const offsets = ringOffsets(slots);
  const half = ringRadius(slots) + SPIDER_DOT_PX + SPIDER_GRACE_PX;
  const overflow = n - shown.length;

  return (
    <div
      ref={rootRef}
      className={`absolute z-20 ${collapsing ? "pointer-events-none" : ""}`}
      style={{
        left: spider.center.x - half,
        top: spider.center.y - half,
        width: 2 * half,
        height: 2 * half,
      }}
      onMouseLeave={onClose}
      // The overlay sits above the canvas and would eat the zoom gesture: collapse so the next wheel reaches the map.
      onWheel={onClose}
    >
      {shown.map((p, i) => {
        const colour = p.detected === 1 ? colors.detected : colors.base;
        const selected = p.id === selectedId;
        return (
          <button
            key={p.id}
            type="button"
            aria-label={`Co-located event ${i + 1} of ${n}`}
            onMouseEnter={() => {
              // At mount every dot sits under the pointer; only a fanned-out dot is a hover target.
              if (!out) return;
              onPinHover({
                id: p.id,
                x: spider.center.x + offsets[i].dx,
                y: spider.center.y + offsets[i].dy,
              });
            }}
            onMouseLeave={() => onPinHover(null)}
            onClick={() => onSelect(p.id)}
            // The dot stays SPIDER_DOT_PX wide; on a coarse pointer the pseudo-element grows the hit area to
            // 32px (12px plus 10px each side) for a fingertip. Gated on `pointer-coarse:` so a mouse keeps
            // its exact 12px target and no box steals a neighbour's hover.
            className="absolute rounded-full cursor-pointer transition-transform duration-150 ease-out before:absolute pointer-coarse:before:-inset-2.5 before:content-['']"
            style={{
              left: half - SPIDER_DOT_PX / 2,
              top: half - SPIDER_DOT_PX / 2,
              width: SPIDER_DOT_PX,
              height: SPIDER_DOT_PX,
              backgroundColor: colour,
              border: selected
                ? `2px solid ${colors.stroke}`
                : `1px solid ${colour}`,
              transform: out
                ? `translate(${offsets[i].dx}px, ${offsets[i].dy}px)`
                : "translate(0, 0)",
            }}
          />
        );
      })}
      {capped && (
        <span
          role="img"
          aria-label={`${overflow} more co-located events`}
          title={`${overflow} more co-located events`}
          className="absolute flex items-center justify-center rounded-full text-[9px] font-medium text-white transition-transform duration-150 ease-out"
          style={{
            left: half - 9,
            top: half - 9,
            minWidth: 18,
            height: 18,
            padding: "0 3px",
            backgroundColor: colors.base,
            transform: out
              ? `translate(${offsets[slots - 1].dx}px, ${offsets[slots - 1].dy}px)`
              : "translate(0, 0)",
          }}
        >
          +{overflow}
        </span>
      )}
    </div>
  );
}

/** Clustered event and low-zoom site pins, stacked rings, and lazy pin hover previews. */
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

  const [spider, setSpider] = useState<SpiderStack | null>(null);
  const [spiderClosing, setSpiderClosing] = useState(false);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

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

  const [previewEntry, setPreviewEntry] = useState<EventDetail | null>(null);
  const [previewError, setPreviewError] = useState(false);
  const previewIdRef = useRef<string | null>(null);
  const detailCacheRef = useRef<
    globalThis.Map<string, EventDetail | Promise<EventDetail>>
  >(new globalThis.Map());

  const { hover: preview, setHover: hoverPin } = useMapHoverIntent<PreviewTarget>({
    enabled: pinPreview,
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

  const clearCloseTimer = useCallback(() => {
    if (closeTimerRef.current) {
      clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  }, []);
  useEffect(() => clearCloseTimer, [clearCloseTimer]);

  const openSpider = useCallback(
    (stack: SpiderStack) => {
      clearCloseTimer();
      setSpiderClosing(false);
      // The ring replaces any plain pin preview under the cursor.
      hoverPin(null);
      // Re-hovering the same stack keeps the open ring and its animation.
      setSpider((cur) => (cur && cur.key === stack.key ? cur : stack));
    },
    [clearCloseTimer, hoverPin],
  );
  const closeSpider = useCallback(() => {
    hoverPin(null);
    if (closeTimerRef.current) return;
    setSpiderClosing(true);
    closeTimerRef.current = setTimeout(() => {
      closeTimerRef.current = null;
      setSpider(null);
      setSpiderClosing(false);
    }, SPIDER_MERGE_MS);
  }, [hoverPin]);
  const handlePinClick = useCallback(
    (id: string) => {
      // Opening the side panel likely precedes an edit: drop the cached preview so the next hover refetches.
      detailCacheRef.current.delete(id);
      hoverPin(null);
      onPointClick?.(id);
    },
    [hoverPin, onPointClick],
  );
  const selectFromSpider = useCallback(
    (id: string) => {
      clearCloseTimer();
      setSpider(null);
      setSpiderClosing(false);
      handlePinClick(id);
    },
    [clearCloseTimer, handlePinClick],
  );

  // While a ring is out its stack is hidden underneath: the cluster circle by `cluster_id`,
  // unclustered circles by event id. On close the filters relax so circles re-merge.
  const clusterFilter = useCallback(
    (count: ExpressionSpecification): FilterSpecification => {
      const base: unknown[] = ["all", ["has", "point_count"], [">", count, 0]];
      if (spider?.clusterId != null) base.push(["!=", ["get", "cluster_id"], spider.clusterId]);
      return base as FilterSpecification;
    },
    [spider],
  );
  const spiderHiddenIds = useMemo<unknown | null>(() => {
    if (!spider || spider.clusterId != null) return null;
    return [
      "!",
      ["in", ["get", "id"], ["literal", spider.points.map((p) => p.id)]],
    ];
  }, [spider]);
  const pointFilter = useCallback(
    (selectedFlag: 0 | 1): FilterSpecification => {
      const base: unknown[] = [
        "all",
        ["!", ["has", "point_count"]],
        ["==", ["get", "stack_count"], 1],
        ["==", ["get", "selected"], selectedFlag],
      ];
      if (spiderHiddenIds) base.push(spiderHiddenIds);
      return base as FilterSpecification;
    },
    [spiderHiddenIds],
  );
  const stackFilter = useMemo<FilterSpecification>(() => {
    const base: unknown[] = [
      "all",
      ["!", ["has", "point_count"]],
      ["has", "stack_rep"],
    ];
    if (spiderHiddenIds) base.push(spiderHiddenIds);
    return base as FilterSpecification;
  }, [spiderHiddenIds]);

  // Group co-located points (~1 m epsilon grid, `groupStacks`): all stay in the source so cluster
  // counts stay true, but past the ceiling only the first renders, as the counted stack badge.
  const geojson = useMemo<FeatureCollection>(() => {
    const features: Feature[] = [];
    for (const stack of groupStacks(points.map(mapPointFields), (p) => p)) {
      const stackCount = stack.length;
      const members = stack.map(({ id, detected }) => ({ id, detected }));
      const anySelected = stack.some((p) => p.id === selectedId);
      stack.forEach(({ id, lat, lng, detected }, i) => {
        features.push({
          type: "Feature",
          properties: {
            id,
            selected: id === selectedId ? 1 : 0,
            // 1 for a step already walked past (paint takes it to `DIMMED_OPACITY`). Always written so the
            // expression reads a property that exists on every feature.
            dimmed: dimmedIds?.has(id) ? 1 : 0,
            // 1 for a machine detection: painted amber.
            detected,
            stack_count: stackCount,
            ...(stackCount > 1 && i === 0
              ? {
                  stack_rep: 1,
                  stack_members: JSON.stringify(members),
                  stack_selected: anySelected ? 1 : 0,
                }
              : {}),
          },
          geometry: {
            type: "Point",
            coordinates: [lng, lat],
          },
        });
      });
    }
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
  const fadeIn = (full: number) => crossfade(full, [POINTS_ZOOM, HANDOFF_OPACITY, FADE_IN_END, full]);

  // A points swap rebuilds the source and supercluster reassigns cluster ids: an open ring could
  // hide the wrong cluster and reference filtered-out events. Reset the overlay and preview.
  useEffect(() => {
    clearCloseTimer();
    setSpider(null);
    setSpiderClosing(false);
    hoverPin(null);
  }, [geojson, clearCloseTimer, hoverPin]);

  return (
    <>
      <StackInteractions
        onPointClick={handlePinClick}
        onSpiderOpen={openSpider}
        onSpiderClose={closeSpider}
        onPinHover={hoverPin}
        spider={spider}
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
          filter={clusterFilter(SITE_COUNT)}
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
          filter={clusterFilter(POINT_COUNT)}
          paint={{
            "circle-color": clusterColor(marker, POINT_COUNT),
            "circle-opacity": fadeOut(CLUSTER_OPACITY),
            "circle-radius": clusterRadius(POINT_COUNT),
          }}
        />

        <Layer
          id={CLUSTER_COUNT_LAYER}
          type="symbol"
          filter={clusterFilter(POINT_COUNT)}
          layout={clusterCountLayout(POINT_COUNT)}
          paint={{
            "text-color": CLUSTER_COUNT_COLOR,
            "text-opacity": fadeOut(1),
          }}
        />

        <Layer
          id={SELECTED_POINT_LAYER}
          type="circle"
          filter={pointFilter(1)}
          paint={{
            "circle-radius": SELECTED_POINT_RADIUS,
            "circle-color": ["case", ["==", ["get", "detected"], 1], DETECTED, marker.base],
            "circle-stroke-color": selectedStroke,
            "circle-stroke-width": SELECTED_STROKE_WIDTH,
            "circle-opacity": 1,
          }}
        />

        <Layer
          id={POINT_LAYER}
          type="circle"
          filter={pointFilter(0)}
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
          id={STACK_LAYER}
          type="circle"
          filter={stackFilter}
          paint={{
            "circle-radius": 12,
            "circle-color": marker.base,
            "circle-opacity": fadeIn(CLUSTER_OPACITY),
            "circle-stroke-color": selectedStroke,
            "circle-stroke-width": ["case", ["==", ["get", "stack_selected"], 1], SELECTED_STROKE_WIDTH, 0],
          }}
        />

        <Layer
          id={STACK_COUNT_LAYER}
          type="symbol"
          filter={stackFilter}
          layout={clusterCountLayout(STACK_COUNT)}
          paint={{
            "text-color": CLUSTER_COUNT_COLOR,
            "text-opacity": fadeIn(1),
          }}
        />
      </Source>

      {spider && (
        <SpiderRing
          key={spider.key}
          spider={spider}
          selectedId={selectedId}
          colors={{
            base: marker.base,
            detected: DETECTED,
            stroke: selectedStroke,
          }}
          collapsing={spiderClosing}
          onSelect={selectFromSpider}
          onClose={closeSpider}
          onPinHover={hoverPin}
        />
      )}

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
