"use client";

import { useEffect, useRef } from "react";
import { useMap } from "react-map-gl/maplibre";

import type { CoordinatePair } from "@/lib/coordinates";
import type { MapBounds } from "@/lib/viewport";
import { goToPoint } from "./GoToCoordinatesControl";

// Ceiling for a `fitBounds` camera: a single-point box has no scale of its own, so cap at a regional read.
export const FIT_MAX_ZOOM = 9;
// Padding (px) so an extreme point doesn't sit under the map controls.
const FIT_PADDING = 32;

// `flyTo` landing zoom (the `fitBounds` ceiling, so a sequence frame and one item read at the same
// scale) and flight duration. A reader zoomed in past it keeps their zoom.
const FLY_ZOOM = FIT_MAX_ZOOM;
const FLY_MS = 900;

/** Reports the visible rectangle to the parent (`/events/points` requires a bbox): once the map
 * exists, then on every move-end. Not hung off the style `load` event: `getBounds()` answers right
 * away, and waiting for `load` would tie the catalog fetch to the basemap CDN. */
export function BoundsReporter({
  onBoundsChange,
}: {
  onBoundsChange?: (bounds: MapBounds) => void;
}) {
  const { current: map } = useMap();
  useEffect(() => {
    if (!map || !onBoundsChange) return;
    // LngLat objects, unwrapped past the antimeridian: flatten and let `lib/viewport` normalise.
    const report = () => {
      const b = map.getBounds();
      onBoundsChange({
        south: b.getSouth(),
        west: b.getWest(),
        north: b.getNorth(),
        east: b.getEast(),
      });
    };
    report();
    map.on("moveend", report);
    return () => {
      map.off("moveend", report);
    };
  }, [map, onBoundsChange]);
  return null;
}

/** Frames the camera on a bounds box. Keys on the four numbers, so an equal box doesn't re-fit.
 * A resize keeps the centre and zoom, so a container that changes size after the fit (a layout
 * settling, a window crossing a breakpoint) would cut the box: each resize frames it again while
 * the camera still holds the fitted frame, and never after a pan, a zoom or a flight. */
export function FitBoundsCamera({ bounds, maxZoom }: { bounds: MapBounds; maxZoom: number }) {
  const { current: map } = useMap();
  const { west, south, east, north } = bounds;

  useEffect(() => {
    if (!map) return;
    const camera = () => `${map.getCenter().toArray().join(",")} ${map.getZoom()}`;
    let framed = "";
    const fit = () => {
      map.fitBounds(
        [
          [west, south],
          [east, north],
        ],
        { padding: FIT_PADDING, maxZoom, duration: 0 },
      );
      framed = camera();
    };
    const refit = () => {
      if (camera() === framed) fit();
    };
    fit();
    map.on("resize", refit);
    return () => {
      map.off("resize", refit);
    };
  }, [map, west, south, east, north, maxZoom]);

  return null;
}

/** Flies the camera to a point whenever it changes (the case page follows a step). The
 * first target is skipped: the reader opens framed on the whole sequence. No `essential` flag,
 * so reduced motion gets the camera without the flight. Mounted for the map's life even while
 * the target is null, so the latch is spent once on the caller's frame. */
export function FlyToCamera({ target }: { target: { lat: number; lng: number } | null }) {
  const { current: map } = useMap();
  const framed = useRef(false);
  const lat = target?.lat ?? null;
  const lng = target?.lng ?? null;

  useEffect(() => {
    if (!map) return;
    if (!framed.current) {
      framed.current = true;
      return;
    }
    if (lat === null || lng === null) return;
    map.flyTo({
      center: [lng, lat],
      zoom: Math.max(map.getZoom(), FLY_ZOOM),
      duration: FLY_MS,
    });
  }, [map, lat, lng]);

  return null;
}

/** Centres the camera on each new `target` object, so the same coordinate typed twice goes twice. */
export function GoToCamera({ target }: { target: CoordinatePair | null }) {
  const { current: map } = useMap();
  useEffect(() => {
    if (map && target) goToPoint(map, target);
  }, [map, target]);
  return null;
}
