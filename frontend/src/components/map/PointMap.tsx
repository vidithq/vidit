"use client";

import { useEffect, useMemo, useRef } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { MapMouseEvent, MapTouchEvent } from "maplibre-gl";
import type { FeatureCollection } from "geojson";

import type { CoordinatePair } from "@/lib/coordinates";
import { SITE_MAP_COLORS, paletteMapColors, usePalette } from "@/lib/palette";
import { circlePolygonRing } from "@/lib/siteZone";
import type { MapBounds } from "@/lib/viewport";
import type { MapPoint } from "@/types";
import { useBasemapBrightness } from "./basemapSettings";
import {
  EMPTY_GEOJSON,
  POINT_LAYER,
  POINT_LAYERS,
  POINT_RADIUS,
  presentLayers,
  useUnderEventPins,
} from "./layers";
import Map from "./Map";
import { useLayerDrag } from "./useLayerDrag";

/** The camera a point opens at: a town and its roads. */
const POINT_ZOOM = 12;
/** Ceiling when auto-framing a radius circle, matching `SiteMap` and `ZoneDrawMap`. */
const RADIUS_FIT_MAX_ZOOM = 15;
const RADIUS_FILL_LAYER = "point-radius-fill";
const RADIUS_LINE_LAYER = "point-radius-line";
const RADIUS_LAYERS = [RADIUS_FILL_LAYER, RADIUS_LINE_LAYER];

function pairOf(e: MapMouseEvent | MapTouchEvent): CoordinatePair {
  const { lat, lng } = e.lngLat.wrap();
  return { lat, lng };
}

/** A click on the map moves the pin there, and the pin drags. Each step hands the point, its
 *  longitude wrapped into -180 to 180, to `onPick`. */
function PickInteractions({ onPick }: { onPick: (pair: CoordinatePair) => void }) {
  const { current: map } = useMap();
  useLayerDrag(POINT_LAYERS, { grab: () => true, drag: (e) => onPick(pairOf(e)) });

  // Read through a ref: every step re-renders the caller with a new `onPick`.
  const pickRef = useRef(onPick);
  useEffect(() => {
    pickRef.current = onPick;
  }, [onPick]);
  useEffect(() => {
    if (!map) return;
    // A click on the pin is no move. Filtered because `queryRenderedFeatures` throws on a layer
    // the style does not hold yet.
    const click = (e: MapMouseEvent) => {
      const layers = presentLayers(map, POINT_LAYERS);
      if (layers.length > 0 && map.queryRenderedFeatures(e.point, { layers }).length > 0) return;
      pickRef.current(pairOf(e));
    };
    map.on("click", click);
    return () => {
      map.off("click", click);
    };
  }, [map]);

  return null;
}

function PickPinLayer({
  point,
  draft,
}: {
  point: CoordinatePair | null;
  draft: boolean;
}) {
  const marker = paletteMapColors(usePalette());
  const color = draft ? marker.draft : marker.base;
  const data = useMemo<FeatureCollection>(
    () =>
      point
        ? {
            type: "FeatureCollection",
            features: [
              {
                type: "Feature",
                properties: {},
                geometry: { type: "Point", coordinates: [point.lng, point.lat] },
              },
            ],
          }
        : EMPTY_GEOJSON,
    [point],
  );
  return (
    <Source id="pick-point" type="geojson" data={data}>
      <Layer
        id={POINT_LAYER}
        type="circle"
        paint={{
          "circle-radius": POINT_RADIUS,
          "circle-color": color,
          "circle-stroke-color": color,
          "circle-stroke-width": 1,
        }}
      />
    </Source>
  );
}

function RadiusCircleLayer({ ring }: { ring: [number, number][] | null }) {
  const color = SITE_MAP_COLORS[useBasemapBrightness()].zone;
  useUnderEventPins(RADIUS_LAYERS);
  const data = useMemo<FeatureCollection>(
    () =>
      ring
        ? {
            type: "FeatureCollection",
            features: [
              {
                type: "Feature",
                properties: {},
                geometry: { type: "Polygon", coordinates: [ring] },
              },
            ],
          }
        : EMPTY_GEOJSON,
    [ring],
  );
  return (
    <Source id="point-radius" type="geojson" data={data}>
      <Layer
        id={RADIUS_FILL_LAYER}
        type="fill"
        paint={{ "fill-color": color, "fill-opacity": 0.12 }}
      />
      <Layer
        id={RADIUS_LINE_LAYER}
        type="line"
        paint={{ "line-color": color, "line-width": 2 }}
      />
    </Source>
  );
}

/**
 * The small map of one point, with its pin: the event page's Location block, and the event
 * forms' under the coordinates. With `onPick`, a click on the map moves the pin there and the pin
 * drags; the pin is then no stored event, so a hover opens no card. With `radiusM`, draws a
 * geodesic circle and frames it. A read-only circle has no center pin. No `point` shows the map
 * without a pin. The camera opens on the point and follows `goTo`.
 */
export default function PointMap({
  point,
  id = "point",
  draft = false,
  onPick,
  goTo = null,
  pinPreview,
  zoom,
  radiusM,
}: {
  point: CoordinatePair | null;
  /** The pin's id: the event's on its page, so a hover opens its card. */
  id?: string;
  /** Paints the pin as a machine detection. */
  draft?: boolean;
  onPick?: (pair: CoordinatePair) => void;
  goTo?: CoordinatePair | null;
  /** Overrides hover preview card lookup (defaults to `!onPick`). */
  pinPreview?: boolean;
  /** Initial zoom level when `point` is set (defaults to `POINT_ZOOM`). */
  zoom?: number;
  /** Optional geodesic radius in metres drawn around `point` and framed automatically. */
  radiusM?: number | null;
}) {
  const lat = point?.lat ?? null;
  const lng = point?.lng ?? null;
  const circleRing = useMemo(
    () =>
      lat !== null && lng !== null && radiusM && radiusM > 0
        ? circlePolygonRing({ lat, lng }, radiusM)
        : null,
    [lat, lng, radiusM],
  );
  // Form pickers render a lightweight single-pin layer directly without mounting clusters or previews.
  const points = useMemo<MapPoint[]>(
    () =>
      onPick || circleRing || lat === null || lng === null
        ? []
        : [[id, lat, lng, "", "", draft ? 1 : 0]],
    [onPick, circleRing, id, lat, lng, draft],
  );
  const circleBounds = useMemo<MapBounds | undefined>(() => {
    if (!circleRing || circleRing.length === 0) return undefined;
    let west = Infinity;
    let east = -Infinity;
    let south = Infinity;
    let north = -Infinity;
    for (const [pLng, pLat] of circleRing) {
      if (pLng < west) west = pLng;
      if (pLng > east) east = pLng;
      if (pLat < south) south = pLat;
      if (pLat > north) north = pLat;
    }
    return { south, west, north, east };
  }, [circleRing]);
  return (
    <Map
      points={points}
      center={circleBounds ? undefined : (point ?? undefined)}
      zoom={circleBounds ? undefined : point ? (zoom ?? POINT_ZOOM) : undefined}
      fitBounds={circleBounds}
      fitMaxZoom={circleBounds ? RADIUS_FIT_MAX_ZOOM : undefined}
      goTo={goTo}
      pinPreview={pinPreview ?? !onPick}
      embedded
    >
      {circleRing && <RadiusCircleLayer ring={circleRing} />}
      {onPick && (
        <>
          <PickPinLayer point={point} draft={draft} />
          <PickInteractions onPick={onPick} />
        </>
      )}
    </Map>
  );
}
