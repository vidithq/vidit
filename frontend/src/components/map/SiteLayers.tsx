"use client";

import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { Layer, Source, useMap } from "react-map-gl/maplibre";
import type { ExpressionSpecification, MapLayerMouseEvent } from "maplibre-gl";
import type { FeatureCollection } from "geojson";

import { usePalette } from "@/hooks/usePalette";
import { paletteMapColors } from "@/lib/palette";
import { isCoarsePointer } from "@/lib/pointer";
import {
  SITE_POINT_LAYER,
  SITE_POINT_MAX_ZOOM,
  SITE_RING_WIDTH_PX,
  SITE_ZONE_FILL_OPACITY,
  presentTapLayers,
  useUnderEventPins,
  type MapSite,
} from "./layers";
import { MapPreviewCard } from "./MapPreviewCard";
import { useMapHoverIntent } from "./useMapHoverIntent";

const FILL = "sites-zone-fill";
const LINE = "sites-zone-line";
const SITE_LAYERS = [FILL, SITE_POINT_LAYER];
const ZONE_LAYERS = [FILL, LINE];

const SELECTED: ExpressionSpecification = ["==", ["get", "selected"], 1];

/** A hovered site: its id and the pointer in map-container px. */
interface HoverTarget {
  id: string;
  x: number;
  y: number;
}

/**
 * The sites layer of a map, mounted as `<Map>` children: the zones from `SITE_POINT_MAX_ZOOM`, under
 * the event pins, in the event pin colour. Below it the sites join `<Map>`'s clusters (its
 * `sites`) instead, where a lone site is a ring. The map prints no site name: the preview and the
 * side panel carry it.
 *
 * With `onSelect`, a zone or a lone site's ring takes the pointer like an event pin: the hand cursor, a
 * click selects it, and with `renderPreview` a mouse resting on it shows that content in the
 * map's preview card after the same hover intent. A pin over the site takes the click and the
 * hover instead.
 */
export function SiteLayers({
  sites,
  selectedId,
  onSelect,
  renderPreview,
}: {
  sites: MapSite[];
  selectedId?: string | null;
  onSelect?: (id: string) => void;
  /** The preview of a hovered site, or null for none. */
  renderPreview?: (id: string) => ReactNode;
}) {
  const { current: map } = useMap();
  const accent = paletteMapColors(usePalette()).base;
  const hoveredIdRef = useRef<string | null>(null);
  const { hover, setHover } = useMapHoverIntent<HoverTarget>({ enabled: !!renderPreview });

  useUnderEventPins(ZONE_LAYERS);

  useEffect(() => {
    if (!map || !onSelect) return;
    const overPin = (point: MapLayerMouseEvent["point"]) => {
      const pins = presentTapLayers(map);
      return pins.length > 0 && map.queryRenderedFeatures(point, { layers: pins }).length > 0;
    };
    const clearHover = () => {
      hoveredIdRef.current = null;
      setHover(null);
    };
    const click = (e: MapLayerMouseEvent) => {
      if (overPin(e.point)) return;
      const id = e.features?.[0]?.properties?.id;
      if (typeof id !== "string") return;
      clearHover();
      onSelect(id);
    };
    // `mousemove`, not `mouseenter` alone: leaving a pin inside a zone resets the cursor while the
    // zone, never left, fires no new enter.
    const move = (e: MapLayerMouseEvent) => {
      map.getCanvas().style.cursor = "pointer";
      // A tap's compatibility `mousemove` would open the card over the panel the tap opens.
      if (isCoarsePointer() || map.isMoving() || overPin(e.point)) {
        clearHover();
        return;
      }
      const id = e.features?.[0]?.properties?.id;
      if (typeof id !== "string" || id === hoveredIdRef.current) return;
      hoveredIdRef.current = id;
      setHover({ id, x: e.point.x, y: e.point.y });
    };
    const leave = () => {
      map.getCanvas().style.cursor = "";
      clearHover();
    };
    map.on("click", SITE_LAYERS, click);
    map.on("mousemove", SITE_LAYERS, move);
    map.on("mouseleave", SITE_LAYERS, leave);
    map.on("movestart", clearHover);
    return () => {
      map.off("click", SITE_LAYERS, click);
      map.off("mousemove", SITE_LAYERS, move);
      map.off("mouseleave", SITE_LAYERS, leave);
      map.off("movestart", clearHover);
    };
  }, [map, onSelect, setHover]);

  const preview = hover && renderPreview ? renderPreview(hover.id) : null;

  const zones = useMemo<FeatureCollection>(
    () => ({
      type: "FeatureCollection",
      features: sites.map((site) => ({
        type: "Feature",
        properties: { id: site.id, selected: site.id === selectedId ? 1 : 0 },
        geometry: site.zone,
      })),
    }),
    [sites, selectedId],
  );

  return (
    <>
      <Source id="sites-zones" type="geojson" data={zones}>
        <Layer
          id={FILL}
          minzoom={SITE_POINT_MAX_ZOOM}
          type="fill"
          paint={{
            "fill-color": accent,
            "fill-opacity": ["case", SELECTED, 0.22, SITE_ZONE_FILL_OPACITY],
          }}
        />
        <Layer
          id={LINE}
          minzoom={SITE_POINT_MAX_ZOOM}
          type="line"
          paint={{
            "line-color": accent,
            "line-width": ["case", SELECTED, 3, SITE_RING_WIDTH_PX],
          }}
        />
      </Source>
      {hover && preview && (
        <MapPreviewCard x={hover.x} y={hover.y}>
          {preview}
        </MapPreviewCard>
      )}
    </>
  );
}
