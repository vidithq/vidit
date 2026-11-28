"use client";

import { useEffect, useMemo, useRef } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { FeatureCollection } from "geojson";
import type { MapMouseEvent, MapTouchEvent } from "maplibre-gl";

import type { CoordinatePair } from "@/lib/coordinates";
import {
  locationOverlayBounds,
  PROOF_POINT_ROLE_LABELS,
  type EventProofPoint,
  type LocationFootprint,
} from "@/lib/osaFields";
import { SITE_MAP_COLORS } from "@/lib/palette";
import type { MapPoint } from "@/types";
import { useBasemapBrightness } from "./basemapSettings";
import { POINT_LAYERS } from "./layers";
import Map from "./Map";
import { useUnderEventPins } from "./SiteLayers";
import { useLayerDrag } from "./useLayerDrag";

/** The camera a point opens at: a town and its roads. */
const POINT_ZOOM = 12;
const OVERLAY_FIT_MAX_ZOOM = 15;

const FOOTPRINT_FILL = "event-footprint-fill";
const FOOTPRINT_LINE = "event-footprint-line";
const PROOF_POINT_CIRCLE = "event-proof-points-circle";
const PROOF_POINT_LABEL = "event-proof-points-label";
const OVERLAY_LAYERS = [FOOTPRINT_FILL, FOOTPRINT_LINE, PROOF_POINT_CIRCLE, PROOF_POINT_LABEL];

const PROOF_POINT_COLORS = {
  landmark: "#38bdf8",
  candidate: "#f59e0b",
  camera: "#a78bfa",
} as const;

function EventOverlays({
  footprint,
  proofPoints,
}: {
  footprint: LocationFootprint | null;
  proofPoints: readonly EventProofPoint[];
}) {
  const colors = SITE_MAP_COLORS[useBasemapBrightness()];
  useUnderEventPins(OVERLAY_LAYERS);

  const footprintData = useMemo<FeatureCollection>(
    () =>
      footprint
        ? {
            type: "FeatureCollection",
            features: [{ type: "Feature", properties: {}, geometry: footprint }],
          }
        : { type: "FeatureCollection", features: [] },
    [footprint],
  );

  const proofPointsData = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features: proofPoints.map((p) => ({
        type: "Feature",
        properties: {
          id: p.id,
          role: p.role,
          displayLabel: p.label?.trim() || PROOF_POINT_ROLE_LABELS[p.role],
        },
        geometry: { type: "Point", coordinates: [p.lng, p.lat] },
      })),
    }),
    [proofPoints],
  );

  return (
    <>
      {footprint && (
        <Source id="event-footprint" type="geojson" data={footprintData}>
          <Layer
            id={FOOTPRINT_FILL}
            type="fill"
            paint={{ "fill-color": colors.zone, "fill-opacity": 0.14 }}
          />
          <Layer
            id={FOOTPRINT_LINE}
            type="line"
            paint={{ "line-color": colors.zone, "line-width": 2 }}
          />
        </Source>
      )}
      {proofPoints.length > 0 && (
        <Source id="event-proof-points" type="geojson" data={proofPointsData}>
          <Layer
            id={PROOF_POINT_CIRCLE}
            type="circle"
            paint={{
              "circle-radius": 5.5,
              "circle-color": [
                "match",
                ["get", "role"],
                "landmark",
                PROOF_POINT_COLORS.landmark,
                "candidate",
                PROOF_POINT_COLORS.candidate,
                "camera",
                PROOF_POINT_COLORS.camera,
                PROOF_POINT_COLORS.landmark,
              ],
              "circle-stroke-color": colors.halo,
              "circle-stroke-width": 1.5,
            }}
          />
          <Layer
            id={PROOF_POINT_LABEL}
            type="symbol"
            layout={{
              "text-field": ["get", "displayLabel"],
              "text-font": ["Montserrat Medium"],
              "text-size": 11,
              "text-offset": [0, 1.1],
              "text-anchor": "top",
              "text-optional": true,
            }}
            paint={{
              "text-color": colors.zone,
              "text-halo-color": colors.halo,
              "text-halo-width": 1.2,
            }}
          />
        </Source>
      )}
    </>
  );
}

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
      const layers = POINT_LAYERS.filter((layer) => map.getLayer(layer));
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
  footprint = null,
  proofPoints = [],
  onPick,
  goTo = null,
}: {
  point: CoordinatePair | null;
  /** The pin's id: the event's on its page, so a hover opens its card. */
  id?: string;
  /** Paints the pin as a machine detection. */
  detected?: boolean;
  /** Optional GeoJSON Polygon or MultiPolygon footprint drawn under the event pin. */
  footprint?: LocationFootprint | null;
  /** Optional OSA proof points (landmark, candidate, camera) drawn beside the event pin. */
  proofPoints?: readonly EventProofPoint[];
  onPick?: (pair: CoordinatePair) => void;
  goTo?: CoordinatePair | null;
}) {
  const lat = point?.lat ?? null;
  const lng = point?.lng ?? null;
  // [id, lat, lng] and the detected flag; the two date slots are inert.
  const points = useMemo<MapPoint[]>(
    () => (lat === null || lng === null ? [] : [[id, lat, lng, "", "", detected ? 1 : 0]]),
    [id, lat, lng, detected],
  );
  const hasOverlays = footprint !== null || proofPoints.length > 0;
  const overlayBounds = useMemo(
    () => (!onPick && hasOverlays ? locationOverlayBounds(point, footprint, proofPoints) : null),
    [onPick, hasOverlays, point, footprint, proofPoints],
  );
  return (
    <Map
      points={points}
      center={overlayBounds ? undefined : (point ?? undefined)}
      zoom={overlayBounds ? undefined : point ? POINT_ZOOM : undefined}
      fitBounds={overlayBounds ?? undefined}
      fitMaxZoom={overlayBounds ? OVERLAY_FIT_MAX_ZOOM : undefined}
      goTo={goTo}
      pinPreview={!onPick}
      embedded
    >
      {hasOverlays && <EventOverlays footprint={footprint} proofPoints={proofPoints} />}
      {onPick && <PickInteractions onPick={onPick} />}
    </Map>
  );
}
