"use client";

import { useId, useState } from "react";
import dynamic from "next/dynamic";

import { CoordinateInputs } from "@/components/records/CoordinateInputs";
import { LocationCard } from "@/components/records/LocationCard";
import { ZoneEditor, type useDrawHistory } from "@/components/sites/ZoneEditor";
import { Card } from "@/components/ui/Card";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { Switch } from "@/components/ui/Switch";
import {
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  ASSIST_RADIUS_PRESETS,
} from "@/lib/assist";
import { coordinatePair, pairInputs, type CoordinatePair } from "@/lib/coordinates";
import { formatDistance } from "@/lib/format";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

export type SearchAreaShape = "circle" | "polygon";

const SHAPE_OPTIONS: SegmentedControlOption<SearchAreaShape>[] = [
  { value: "circle", label: "Radius" },
  { value: "polygon", label: "Polygon" },
];

const pairKey = (pair: CoordinatePair | null) => (pair ? `${pair.lat},${pair.lng}` : null);

/**
 * Optional search area card for `Geolocate` mode. Starts collapsed as a single row with the toggle
 * off; toggling on reveals either a centre + radius picker (`PointMap` + `CoordinateInputs`) or a
 * polygon contour editor (`ZoneEditor`).
 */
export function AssistSearchAreaCard({
  enabled,
  onToggle,
  shape,
  onShapeChange,
  lat,
  setLat,
  lng,
  setLng,
  radiusM,
  setRadiusM,
  drawHistory,
}: {
  enabled: boolean;
  onToggle: (next: boolean) => void;
  shape: SearchAreaShape;
  onShapeChange: (next: SearchAreaShape) => void;
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  radiusM: number;
  setRadiusM: (v: number) => void;
  drawHistory: ReturnType<typeof useDrawHistory>;
}) {
  const radiusId = useId();
  const pair = coordinatePair(lat, lng);
  const key = pairKey(pair);
  const [seen, setSeen] = useState(key);
  const [picked, setPicked] = useState<string | null>(null);
  const [goTo, setGoTo] = useState<CoordinatePair | null>(null);

  if (key !== seen) {
    setSeen(key);
    if (key !== picked) {
      if (picked !== null) setPicked(null);
      if (pair) setGoTo(pair);
    }
  }

  const pick = (point: CoordinatePair) => {
    const typed = pairInputs(point);
    setPicked(pairKey(coordinatePair(typed.lat, typed.lng)));
    setLat(typed.lat);
    setLng(typed.lng);
  };

  return (
    <Card as="section" aria-label="Search area">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <SectionEyebrow title="Search area" margin="none" />
          <span className="text-xs text-neutral-500">Optional</span>
        </div>
        <Switch
          on={enabled}
          onToggle={() => onToggle(!enabled)}
          aria-label="Restrict search area"
        />
      </div>

      {enabled && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <SegmentedControl<SearchAreaShape>
              aria-label="Search area shape"
              options={SHAPE_OPTIONS}
              value={shape}
              onChange={onShapeChange}
            />
            {shape === "circle" && (
              <span className="text-xs text-neutral-400">
                Radius: {formatDistance(radiusM)}
              </span>
            )}
          </div>

          {shape === "circle" ? (
            <LocationCard
              label="Search radius center"
              map={<PointMap point={pair} onPick={pick} goTo={goTo} />}
              field={
                <div className="space-y-3">
                  <div className="space-y-1.5">
                    <FieldLabel label="Center coordinates" />
                    <CoordinateInputs
                      lat={lat}
                      setLat={setLat}
                      lng={lng}
                      setLng={setLng}
                      idPrefix="assist-area-"
                      required
                    />
                  </div>
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <FieldLabel label="Search radius" htmlFor={radiusId} />
                      <span className="font-mono text-xs text-neutral-200">
                        {formatDistance(radiusM)}
                      </span>
                    </div>
                    <input
                      id={radiusId}
                      type="range"
                      min={ASSIST_RADIUS_MIN_M}
                      max={ASSIST_RADIUS_MAX_M}
                      step={250}
                      value={radiusM}
                      onChange={(e) => setRadiusM(Number(e.target.value))}
                      className="w-full accent-orange-500 cursor-pointer"
                    />
                    <div className="flex flex-wrap gap-1.5">
                      {ASSIST_RADIUS_PRESETS.map((preset) => (
                        <Pill
                          key={preset}
                          tone={radiusM === preset ? "accent" : "neutral"}
                          onClick={() => setRadiusM(preset)}
                        >
                          {formatDistance(preset)}
                        </Pill>
                      ))}
                    </div>
                  </div>
                </div>
              }
            />
          ) : (
            <ZoneEditor history={drawHistory} label="Search area polygon" />
          )}
        </div>
      )}
    </Card>
  );
}
