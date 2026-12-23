"use client";

import { ZoneEditor, type ZoneShape, type useDrawHistory } from "@/components/sites/ZoneEditor";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  ASSIST_RADIUS_PRESETS,
  type AssistMode,
} from "@/lib/assist";

/** Maximum polygon area for a search area, matching a 25 km radius circle (~1,963 km2). */
export const ASSIST_MAX_AREA_KM2 = 2000;

/** The shape sets the run: a target location is proved, a search area or no location is searched. */
export function assistModeOf(shape: ZoneShape): AssistMode {
  return shape === "point" ? "prove" : "geolocate";
}

/**
 * Location section of `/assist`, one `ZoneEditor` for the three things an analyst can know about
 * the place: a search radius, a search polygon, or the target location itself. The radius center
 * and the target location share their coordinates, so a switch between them keeps the pin. An
 * empty search area submits an unconstrained geolocation run.
 */
export function AssistLocationCard({
  shape,
  onShapeChange,
  lat,
  setLat,
  lng,
  setLng,
  radiusM,
  retryRadiusM,
  setRadiusM,
  drawHistory,
  center,
}: {
  shape: ZoneShape;
  onShapeChange: (next: ZoneShape) => void;
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  radiusM: number;
  retryRadiusM: number;
  setRadiusM: (v: number) => void;
  drawHistory: ReturnType<typeof useDrawHistory>;
  /** Opens the map on coordinates the page was prefilled with. */
  center?: { lat: number; lng: number; zoom: number };
}) {
  return (
    <section>
      <SectionEyebrow title="Location" concept="assist_location" />
      <Card dense className="space-y-3">
        <ZoneEditor
          history={drawHistory}
          shape={shape}
          onShapeChange={onShapeChange}
          pointLabel="Target location"
          circle={{
            lat,
            setLat,
            lng,
            setLng,
            radiusM,
            setRadiusM,
            minM: Math.min(ASSIST_RADIUS_MIN_M, retryRadiusM),
            maxM: Math.max(ASSIST_RADIUS_MAX_M, retryRadiusM),
            presets: ASSIST_RADIUS_PRESETS,
          }}
          center={center}
          label="Location"
          subject="search area"
          maxAreaKm2={ASSIST_MAX_AREA_KM2}
        />
        <p className="text-xs text-neutral-500">
          {shape === "point"
            ? "Assist builds a proof that the footage shows this location."
            : "Optional. Assist searches inside this area, or everywhere when it is empty."}
        </p>
      </Card>
    </section>
  );
}
