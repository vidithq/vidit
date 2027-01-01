"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import MapGL, { AttributionControl, NavigationControl, useMap } from "react-map-gl/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";
import type { StyleSpecification } from "maplibre-gl";

import { getRuntimeConfig } from "@/lib/runtimeConfig";
import { useTheme } from "@/lib/theme";
import type { CoordinatePair } from "@/lib/coordinates";
import type { MapBounds } from "@/lib/viewport";
import type { MapPoint } from "@/types";
import { BASEMAP_PRESETS, BLANK_STYLE, carryOverlays, resolvePreset } from "./basemap";
import { useBasemapSettings } from "./basemapSettings";
import { BasemapControl } from "./BasemapControl";
import { BasemapFailureNotice } from "./BasemapFailureNotice";
import { CoordinateGrid } from "./CoordinateGrid";
import { EventClusterLayers } from "./EventClusterLayers";
import { GoogleSatelliteAttribution } from "./GoogleSatelliteAttribution";
import {
  createGoogleSatelliteSession,
  getCachedGoogleSatelliteSession,
  googleSatelliteStyle,
  type GoogleTilesSession,
} from "./googleTiles";
import { GoToCoordinatesControl } from "./GoToCoordinatesControl";
import type { MapSite } from "./layers";
import {
  BoundsReporter,
  FIT_MAX_ZOOM,
  FitBoundsCamera,
  FlyToCamera,
  GoToCamera,
} from "./MapCameras";
import "./maplibreWorker";
import { SatelliteOverlays } from "./SatelliteOverlays";
import { guardedMaplibre, supportsMaplibreWebGL, WebGLUnavailableError } from "./webgl";

// Zoom floor: at 1.8 the globe stays fully visible with a small margin (2.1 clips the poles on a laptop).
const MIN_ZOOM = 1.8;
const EMPTY_POINTS: MapPoint[] = [];

interface MapProps {
  points?: MapPoint[];
  selectedId?: string | null;
  onPointClick?: (id: string) => void;
  /** Sites clustered with the points below `SITE_POINT_MAX_ZOOM`, a lone one drawn as a ring.
   * `SiteLayers` draws their zones and takes their clicks. */
  sites?: readonly MapSite[];
  selectedSiteId?: string | null;
  className?: string;
  center?: { lat: number; lng: number };
  zoom?: number;
  /** Frame the camera on this box instead of `center`/`zoom`, for views derived from their own
   * content (profile map). Applied on mount and on change. `east` may exceed 180 for a box
   * crossing the antimeridian, as MapLibre reads it. */
  fitBounds?: MapBounds;
  /** Flies the camera here on change. The first value is the caller's own frame and moves nothing.
   * Null leaves the camera where it is. */
  flyTo?: { lat: number; lng: number } | null;
  /** Centres the camera on each new object, a coordinate typed beside the map (`goToPoint`). */
  goTo?: CoordinatePair | null;
  /** Adds the go-to-coordinates control beside the basemap control. */
  goToControl?: boolean;
  /** Ids drawn at reduced strength (steps already walked past). A dimmed pin keeps its colour
   * and click; the selected pin is never dimmed. */
  dimmedIds?: ReadonlySet<string>;
  // Reports pan/zoom on every move-end so the parent can persist it; the map stays uncontrolled.
  onViewChange?: (view: { latitude: number; longitude: number; zoom: number }) => void;
  // Reports the visible rectangle once the map exists and on every move-end (`/events/points`
  // requires a bbox). Separate from onViewChange, which skips the layout move-end.
  onBoundsChange?: (bounds: MapBounds) => void;
  /** Marks a map inside a scrolling article (event page, profile map). `cooperativeGestures` hands
   * the one-finger swipe back to the page (two fingers pan, Command or Ctrl plus wheel zooms).
   * `/map` leaves it unset: there the map is the page. */
  embedded?: boolean;
  /** Ceiling for the `fitBounds` camera, for content smaller than a region (a site's zone). */
  fitMaxZoom?: number;
  /** Opens a hovered pin's event card. Off where the pin is no stored event (a form's point). */
  pinPreview?: boolean;
  /** Extra sources and layers, drawn under the event pins (see `useUnderEventPins`). */
  children?: ReactNode;
}

/** Applies the basemap style. The map mounts on `BLANK_STYLE`; every later style swaps in with
 *  MapLibre's diff, which keeps the overlays (`carryOverlays`) and turns an option change into
 *  `setLayoutProperty` and `setFilter` calls. The first swap rebuilds from scratch: a diff against
 *  a style still loading would fail and fall back to the same rebuild, with a console warning. */
function BasemapStyle({ style }: { style: StyleSpecification | null }) {
  const { current: map } = useMap();
  const applied = useRef<StyleSpecification | null>(null);
  useEffect(() => {
    if (!map || !style || applied.current === style) return;
    const first = applied.current === null;
    applied.current = style;
    map.getMap().setStyle(style, { diff: !first, transformStyle: carryOverlays });
  }, [map, style]);
  return null;
}

// Dev-only camera handle for the promo recordings, whose tooling is maintained separately: exposes the
// maplibre instance for Playwright easeTo moves. Gated at the render site, so never mounted in production.
function DevMapHandle() {
  const { current: map } = useMap();
  useEffect(() => {
    if (!map) return;
    const w = window as unknown as { __viditMap?: unknown };
    w.__viditMap = map.getMap();
    return () => {
      delete w.__viditMap;
    };
  }, [map]);
  return null;
}

export default function Map({
  points,
  selectedId,
  onPointClick,
  sites,
  selectedSiteId,
  className,
  center,
  zoom,
  fitBounds,
  flyTo,
  goTo = null,
  goToControl = false,
  dimmedIds,
  onViewChange,
  onBoundsChange,
  embedded = false,
  fitMaxZoom = FIT_MAX_ZOOM,
  pinPreview = true,
  children,
}: MapProps) {
  // MapLibre needs WebGL2, which Tor Browser and some mobile GPUs lack: show a message, not a black
  // canvas. Every importer loads the map client-only, so the check runs in the browser.
  const [webglMissing, setWebglMissing] = useState(() => !supportsMaplibreWebGL());
  // Skip the first onMoveEnd (initial layout): it carries the values just seeded.
  const firstMoveEndRef = useRef(true);
  const theme = useTheme();
  const [basemap, setBasemap] = useBasemapSettings();
  const [overlaysLoading, setOverlaysLoading] = useState(false);
  const presetId = resolvePreset(basemap.preset, theme);
  const { brightness } = BASEMAP_PRESETS[presetId];
  const googleMapTilesApiKey = getRuntimeConfig().googleMapTilesApiKey;
  const hasGoogleSatellite = googleMapTilesApiKey.length > 0;
  const usesGoogleSatellite = presetId === "satellite" && hasGoogleSatellite;
  const [googleSession, setGoogleSession] = useState<GoogleTilesSession | null>(() =>
    hasGoogleSatellite ? getCachedGoogleSatelliteSession(googleMapTilesApiKey) : null,
  );
  const [googleSessionFailed, setGoogleSessionFailed] = useState(false);

  useEffect(() => {
    if (!usesGoogleSatellite) return;
    let live = true;
    let refreshTimer: ReturnType<typeof setTimeout> | null = null;

    const ensureSession = () => {
      createGoogleSatelliteSession(googleMapTilesApiKey).then(
        (session) => {
          if (!live) return;
          setGoogleSession(session);
          setGoogleSessionFailed(false);
          const refreshInMs = Math.min(
            Math.max(session.expiryMs - Date.now() - 5 * 60 * 1000, 60_000),
            2_000_000_000,
          );
          refreshTimer = setTimeout(ensureSession, refreshInMs);
        },
        () => {
          if (!live) return;
          setGoogleSession(null);
          setGoogleSessionFailed(true);
        },
      );
    };

    ensureSession();
    return () => {
      live = false;
      if (refreshTimer !== null) clearTimeout(refreshTimer);
    };
  }, [usesGoogleSatellite, googleMapTilesApiKey]);

  const basemapStyle = useMemo(() => {
    if (usesGoogleSatellite) {
      return googleSession ? googleSatelliteStyle(googleMapTilesApiKey, googleSession) : null;
    }
    return BASEMAP_PRESETS[presetId].style(basemap);
  }, [usesGoogleSatellite, googleSession, googleMapTilesApiKey, presetId, basemap]);

  const hasClusterFeatures =
    Boolean(onPointClick) ||
    (points !== undefined && points.length > 0) ||
    (sites !== undefined && sites.length > 0);

  if (webglMissing) {
    return (
      <div className={`w-full h-full bg-neutral-950 flex items-center justify-center px-6 ${className || ""}`}>
        <p className="max-w-md text-center text-neutral-400 text-sm">
          The map needs WebGL 2, which your browser has disabled or does not support. If you&apos;re on Tor Browser, switch the security level to Standard.
        </p>
      </div>
    );
  }

  return (
    <div
      className={className || ""}
      style={{ width: "100%", height: "100%", position: "relative" }}
      // Read by the light-basemap tint and the small-map credits in globals.css.
      data-basemap={brightness}
      data-embedded={embedded || undefined}
    >
      <MapGL
        mapLib={guardedMaplibre}
        onError={(evt) => {
          if (evt.error instanceof WebGLUnavailableError) setWebglMissing(true);
          else console.error(evt.error);
        }}
        initialViewState={{
          latitude: center?.lat ?? 48.5,
          longitude: center?.lng ?? 35.0,
          zoom: Math.max(zoom ?? 5, MIN_ZOOM),
        }}
        minZoom={MIN_ZOOM}
        // No symbol fade hold: MapLibre keeps an outgoing tile with symbol buckets alive for fadeDuration
        // (300 ms), so its circles vanish while labels linger. Zero swaps both on the same frame.
        fadeDuration={0}
        onMoveEnd={(evt) => {
          if (firstMoveEndRef.current) {
            firstMoveEndRef.current = false;
            return;
          }
          if (!onViewChange) return;
          const { latitude, longitude, zoom: z } = evt.viewState;
          onViewChange({ latitude, longitude, zoom: z });
        }}
        style={{ width: "100%", height: "100%" }}
        mapStyle={BLANK_STYLE}
        projection="globe"
        attributionControl={false}
        cooperativeGestures={embedded}
      >
        {fitBounds && <FitBoundsCamera bounds={fitBounds} maxZoom={fitMaxZoom} />}
        <FlyToCamera target={flyTo ?? null} />
        <GoToCamera target={goTo} />
        <BoundsReporter onBoundsChange={onBoundsChange} />
        {process.env.NODE_ENV !== "production" && <DevMapHandle />}
        <BasemapStyle style={basemapStyle} />
        <BasemapFailureNotice failed={usesGoogleSatellite && googleSessionFailed} />
        <BasemapControl
          settings={basemap}
          adjustable={BASEMAP_PRESETS[presetId].adjustable}
          googleSatellite={hasGoogleSatellite}
          overlaysLoading={overlaysLoading}
          onChange={setBasemap}
        />
        {goToControl && <GoToCoordinatesControl />}
        <NavigationControl position="bottom-left" showCompass={false} />
        <AttributionControl position="bottom-left" compact={false} />
        {usesGoogleSatellite && googleSession && (
          <GoogleSatelliteAttribution
            apiKey={googleMapTilesApiKey}
            sessionToken={googleSession.session}
            embedded={embedded}
          />
        )}
        {(basemap.dailyImagery || basemap.fires) && (
          <SatelliteOverlays
            imagery={basemap.dailyImagery}
            fires={basemap.fires}
            brightness={brightness}
            onLoadingChange={setOverlaysLoading}
          />
        )}
        {basemap.grid && <CoordinateGrid brightness={brightness} />}
        {/* Before the points source, so on a style load these layers are added first and draw under the pins. */}
        {children}
        {hasClusterFeatures && (
          <EventClusterLayers
            points={points ?? EMPTY_POINTS}
            sites={sites}
            selectedId={selectedId}
            selectedSiteId={selectedSiteId}
            dimmedIds={dimmedIds}
            onPointClick={onPointClick}
            pinPreview={pinPreview}
            brightness={brightness}
            initialZoom={zoom}
          />
        )}
      </MapGL>
    </div>
  );
}
