"use client";

import { useEffect, useRef, useState } from "react";
import { useMap } from "react-map-gl/maplibre";

import { cn } from "@/lib/cn";

import {
  fetchGoogleViewportCopyright,
  viewportBoundsKey,
  type ViewportBounds,
} from "./googleTiles";

const VIEWPORT_DEBOUNCE_MS = 250;

/** Displays the required Google Maps attribution and dynamic viewport copyright returned by
 *  `/tile/v1/viewport`, separated from third-party overlay attributions in MapLibre's control. */
export function GoogleSatelliteAttribution({
  apiKey,
  sessionToken,
  embedded = false,
}: {
  apiKey: string;
  sessionToken: string;
  embedded?: boolean;
}) {
  const { current: map } = useMap();
  const [copyright, setCopyright] = useState<string | null>(null);
  const lastKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!map) return;
    const raw = map.getMap();
    let timer: ReturnType<typeof setTimeout> | null = null;
    let controller: AbortController | null = null;
    let live = true;
    lastKeyRef.current = null;

    const requestAttribution = () => {
      const b = raw.getBounds();
      const bounds: ViewportBounds = {
        zoom: raw.getZoom(),
        north: b.getNorth(),
        south: b.getSouth(),
        east: b.getEast(),
        west: b.getWest(),
      };
      const key = viewportBoundsKey(bounds);
      if (key === lastKeyRef.current) return;
      lastKeyRef.current = key;

      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;

      fetchGoogleViewportCopyright(apiKey, sessionToken, bounds, signal).then(
        (next) => {
          if (live && next) setCopyright(next);
        },
        () => {},
      );
    };

    const schedule = () => {
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(requestAttribution, VIEWPORT_DEBOUNCE_MS);
    };

    requestAttribution();
    raw.on("moveend", schedule);
    return () => {
      live = false;
      if (timer !== null) clearTimeout(timer);
      controller?.abort();
      raw.off("moveend", schedule);
    };
  }, [map, apiKey, sessionToken]);

  return (
    <div
      aria-label="Google Maps attribution"
      className={cn(
        "pointer-events-none absolute right-2 bottom-2 z-10 flex max-w-[calc(100%-6rem)] flex-wrap items-center justify-end gap-x-2 gap-y-0.5 rounded bg-neutral-950/70 text-right text-neutral-100 backdrop-blur-[1px]",
        embedded ? "px-1.5 py-0.5 text-[10px] leading-tight" : "px-2 py-1 text-xs leading-tight",
      )}
    >
      <span className="font-semibold tracking-tight text-white">Google Maps</span>
      {copyright && <span className="text-neutral-200">{copyright}</span>}
    </div>
  );
}
