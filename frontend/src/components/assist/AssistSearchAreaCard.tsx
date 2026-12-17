"use client";

import { ZoneEditor, type useDrawHistory } from "@/components/sites/ZoneEditor";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  ASSIST_RADIUS_PRESETS,
} from "@/lib/assist";

export type SearchAreaShape = "circle" | "polygon";

/** Maximum polygon area for a search area, matching a 25 km radius circle (~1,963 km2). */
export const ASSIST_MAX_AREA_KM2 = 2000;

/**
 * Search area section for `Geolocate` mode, backed by the unified `ZoneEditor` so switching
 * between radius and polygon keeps the same MapLibre instance and camera. Leaving the area empty
 * submits an unconstrained geolocation run.
 */
export function AssistSearchAreaCard({
  shape,
  onShapeChange,
  lat,
  setLat,
  lng,
  setLng,
  radiusM,
  setRadiusM,
  drawHistory,
  zoneCenter,
}: {
  shape: SearchAreaShape;
  onShapeChange: (next: SearchAreaShape) => void;
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  radiusM: number;
  setRadiusM: (v: number) => void;
  drawHistory: ReturnType<typeof useDrawHistory>;
  zoneCenter?: { lat: number; lng: number; zoom: number };
}) {
  return (
    <section>
      <SectionEyebrow title="Search area" />
      <Card dense>
        <ZoneEditor
          history={drawHistory}
          shape={shape}
          onShapeChange={onShapeChange}
          circle={{
            lat,
            setLat,
            lng,
            setLng,
            radiusM,
            setRadiusM,
            minM: ASSIST_RADIUS_MIN_M,
            maxM: ASSIST_RADIUS_MAX_M,
            presets: ASSIST_RADIUS_PRESETS,
          }}
          center={zoneCenter}
          label="Search area"
          subject="search area"
          maxAreaKm2={ASSIST_MAX_AREA_KM2}
        />
      </Card>
    </section>
  );
}
