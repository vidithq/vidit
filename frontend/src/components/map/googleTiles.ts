import type { StyleSpecification } from "maplibre-gl";

import { rasterStyle } from "./basemap";

const TILE_API_ORIGIN = "https://tile.googleapis.com";
const SESSION_REFRESH_MARGIN_MS = 5 * 60 * 1000;
const FALLBACK_SESSION_TTL_MS = 60 * 60 * 1000;

export const GOOGLE_SATELLITE_SOURCE = "google-satellite";

export interface GoogleTilesSession {
  session: string;
  expiryMs: number;
  tileWidth: number;
  tileHeight: number;
}

export interface ViewportBounds {
  zoom: number;
  north: number;
  south: number;
  east: number;
  west: number;
}

// Per-tab in-memory session state only (no tile caching and no persistent storage, per Google Map
// Tiles API terms).
const activeSessions = new Map<string, GoogleTilesSession>();
const pendingSessions = new Map<string, Promise<GoogleTilesSession>>();

function isSessionFresh(session: GoogleTilesSession, nowMs: number): boolean {
  return session.expiryMs - nowMs > SESSION_REFRESH_MARGIN_MS;
}

/** Return the in-memory session for `apiKey` when it is still valid, else null. */
export function getCachedGoogleSatelliteSession(
  apiKey: string,
  nowMs: number = Date.now(),
): GoogleTilesSession | null {
  const existing = activeSessions.get(apiKey);
  if (!existing) return null;
  if (!isSessionFresh(existing, nowMs)) {
    activeSessions.delete(apiKey);
    return null;
  }
  return existing;
}

/** Clear in-memory Google Map Tiles sessions (used on session errors and in tests). */
export function clearGoogleTilesSessionCache(): void {
  activeSessions.clear();
  pendingSessions.clear();
}

function parseExpiryMs(raw: unknown, nowMs: number): number {
  const seconds = typeof raw === "string" ? Number(raw) : typeof raw === "number" ? raw : NaN;
  if (Number.isFinite(seconds) && seconds > 0) {
    return seconds * 1000;
  }
  return nowMs + FALLBACK_SESSION_TTL_MS;
}

/** Create or reuse a Google Map Tiles 2D satellite session directly from the browser. */
export function createGoogleSatelliteSession(
  apiKey: string,
  nowMs: number = Date.now(),
): Promise<GoogleTilesSession> {
  const cached = getCachedGoogleSatelliteSession(apiKey, nowMs);
  if (cached) return Promise.resolve(cached);

  const pending = pendingSessions.get(apiKey);
  if (pending) return pending;

  const url = `${TILE_API_ORIGIN}/v1/createSession?key=${encodeURIComponent(apiKey)}`;
  const request = fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      mapType: "satellite",
      language: "en-US",
      region: "US",
    }),
  })
    .then(async (response) => {
      if (!response.ok) {
        throw new Error(`Google Map Tiles session failed: ${response.status}`);
      }
      const data = (await response.json()) as {
        session?: unknown;
        expiry?: unknown;
        tileWidth?: unknown;
        tileHeight?: unknown;
      };
      if (typeof data.session !== "string" || data.session.length === 0) {
        throw new Error("Google Map Tiles session missing token");
      }
      const session: GoogleTilesSession = {
        session: data.session,
        expiryMs: parseExpiryMs(data.expiry, Date.now()),
        tileWidth: typeof data.tileWidth === "number" && data.tileWidth > 0 ? data.tileWidth : 256,
        tileHeight:
          typeof data.tileHeight === "number" && data.tileHeight > 0 ? data.tileHeight : 256,
      };
      activeSessions.set(apiKey, session);
      return session;
    })
    .finally(() => {
      pendingSessions.delete(apiKey);
    });

  pendingSessions.set(apiKey, request);
  return request;
}

export function googleSatelliteTileUrl(apiKey: string, sessionToken: string): string {
  return `${TILE_API_ORIGIN}/v1/2dtiles/{z}/{x}/{y}?session=${encodeURIComponent(sessionToken)}&key=${encodeURIComponent(apiKey)}`;
}

/** Build a MapLibre raster style backed directly by Google Map Tiles 2D satellite tiles. */
export function googleSatelliteStyle(
  apiKey: string,
  session: GoogleTilesSession,
): StyleSpecification {
  // Google Maps attribution and dynamic viewport copyright render in `<GoogleSatelliteAttribution>`
  // so pan/zoom updates never trigger a MapLibre style swap and stay separated from overlay credits.
  return rasterStyle("Google Satellite", GOOGLE_SATELLITE_SOURCE, {
    type: "raster",
    tiles: [googleSatelliteTileUrl(apiKey, session.session)],
    tileSize: session.tileWidth,
    maxzoom: 22,
    attribution: "",
  });
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

function wrapLongitude(lng: number): number {
  const wrapped = ((((lng + 180) % 360) + 360) % 360) - 180;
  return wrapped === -180 && lng > 0 ? 180 : wrapped;
}

export function normalizeViewportBounds(bounds: ViewportBounds): ViewportBounds {
  const zoom = clamp(Math.round(bounds.zoom), 0, 22);
  const south = clamp(Math.min(bounds.south, bounds.north), -85.0511, 85.0511);
  const north = clamp(Math.max(bounds.south, bounds.north), -85.0511, 85.0511);
  const span = bounds.east - bounds.west;
  if (!Number.isFinite(span) || span >= 360) {
    return { zoom, north, south, west: -180, east: 180 };
  }
  return {
    zoom,
    north,
    south,
    west: wrapLongitude(bounds.west),
    east: wrapLongitude(bounds.east),
  };
}

export function viewportBoundsKey(bounds: ViewportBounds): string {
  const norm = normalizeViewportBounds(bounds);
  return `${norm.zoom}:${norm.north.toFixed(3)}:${norm.south.toFixed(3)}:${norm.east.toFixed(3)}:${norm.west.toFixed(3)}`;
}

/** Fetch the required dynamic copyright attribution string for the active Google Map Tiles viewport. */
export async function fetchGoogleViewportCopyright(
  apiKey: string,
  sessionToken: string,
  bounds: ViewportBounds,
  signal?: AbortSignal,
): Promise<string | null> {
  const norm = normalizeViewportBounds(bounds);
  const params = new URLSearchParams({
    session: sessionToken,
    key: apiKey,
    zoom: String(norm.zoom),
    north: norm.north.toFixed(5),
    south: norm.south.toFixed(5),
    east: norm.east.toFixed(5),
    west: norm.west.toFixed(5),
  });
  const response = await fetch(`${TILE_API_ORIGIN}/tile/v1/viewport?${params.toString()}`, {
    signal,
  });
  if (!response.ok) return null;
  const data = (await response.json()) as { copyright?: unknown };
  if (typeof data.copyright !== "string") return null;
  const trimmed = data.copyright.trim();
  return trimmed.length > 0 ? trimmed : null;
}
