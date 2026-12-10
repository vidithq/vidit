"use client";

import { useEffect, useMemo, useRef } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { MapMouseEvent, MapTouchEvent } from "maplibre-gl";
import type { FeatureCollection } from "geojson";

import type { CoordinatePair } from "@/lib/coordinates";
import { paletteMapColors, usePalette } from "@/lib/palette";
import type { MapPoint } from "@/types";
import { EMPTY_GEOJSON, POINT_LAYER, POINT_LAYERS, POINT_RADIUS, presentLayers } from "./layers";
import Map from "./Map";
import { useLayerDrag } from "./useLayerDrag";

/** The camera a point opens at: a town and its roads. */
const POINT_ZOOM = 12;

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
  detected,
}: {
  point: CoordinatePair | null;
  detected: boolean;
}) {
  const marker = paletteMapColors(usePalette());
  const color = detected ? marker.detected : marker.base;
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

/**
 * The small map of one point, with its pin: the event page's Location block, and the event
 * forms' under the coordinates. With `onPick`, a click on the map moves the pin there and the pin
 * drags; the pin is then no stored event, so a hover opens no card. No `point` shows the map
 * without a pin. The camera opens on the point and follows `goTo`.
 */
export default function PointMap({
  point,
  id = "point",
  detected = false,
  onPick,
  goTo = null,
  pinPreview,
  zoom,
}: {
  point: CoordinatePair | null;
  /** The pin's id: the event's on its page, so a hover opens its card. */
  id?: string;
  /** Paints the pin as a machine detection. */
  detected?: boolean;
  onPick?: (pair: CoordinatePair) => void;
  goTo?: CoordinatePair | null;
  /** Overrides hover preview card lookup (defaults to `!onPick`). */
  pinPreview?: boolean;
  /** Initial zoom level when `point` is set (defaults to `POINT_ZOOM`). */
  zoom?: number;
}) {
  const lat = point?.lat ?? null;
  const lng = point?.lng ?? null;
  // Form pickers render a lightweight single-pin layer directly without mounting clusters or previews.
  const points = useMemo<MapPoint[]>(
    () => (onPick || lat === null || lng === null ? [] : [[id, lat, lng, "", "", detected ? 1 : 0]]),
    [onPick, id, lat, lng, detected],
  );
  return (
    <Map
      points={points}
      center={point ?? undefined}
      zoom={point ? (zoom ?? POINT_ZOOM) : undefined}
      goTo={goTo}
      pinPreview={pinPreview ?? !onPick}
      embedded
    >
      {onPick && (
        <>
          <PickPinLayer point={point} detected={detected} />
          <PickInteractions onPick={onPick} />
        </>
      )}
    </Map>
  );
}
