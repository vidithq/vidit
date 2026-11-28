"use client";

import { useState } from "react";
import dynamic from "next/dynamic";

import { EventLocation } from "@/components/event/EventLocation";
import { CoordinateInputs } from "@/components/event-form/CoordinateInputs";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input, Select } from "@/components/ui/Input";
import { coordinatePair, pairInputs, type CoordinatePair } from "@/lib/coordinates";
import { EVENT_FIELDS } from "@/lib/events";
import {
  CONFIDENCE_LABELS,
  OSA_CONFIDENCES,
  type EventProofPoint,
  type LocationFootprint,
  type OsaConfidence,
} from "@/lib/osaFields";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const pairKey = (pair: CoordinatePair | null) => (pair ? `${pair.lat},${pair.lng}` : null);

interface LocationPickerProps {
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  confidence?: OsaConfidence | null;
  setConfidence?: (v: OsaConfidence | null) => void;
  radiusM?: string;
  setRadiusM?: (v: string) => void;
  footprint?: LocationFootprint | null;
  proofPoints?: readonly EventProofPoint[];
  invalid?: boolean;
}

/** The Location block of every event form: the subject coordinates, labelled **Coordinates** like
 *  the event page's row, over the event page's map with the pin. The label turns red with the
 *  fields when a publish misses them. A click on the map or a drag of the pin writes the
 *  coordinates; a pair typed in the fields moves the pin and centres the map on it. Each source
 *  carries its own capture position. */
export function LocationPicker({
  lat,
  setLat,
  lng,
  setLng,
  confidence = null,
  setConfidence,
  radiusM = "",
  setRadiusM,
  footprint = null,
  proofPoints = [],
  invalid = false,
}: LocationPickerProps) {
  const pair = coordinatePair(lat, lng);
  const key = pairKey(pair);
  // The pair the map last saw, and the last one it wrote: only a pair typed in the fields moves
  // the camera, so a click or a drag leaves the map where the reader holds it.
  const [seen, setSeen] = useState(key);
  const [picked, setPicked] = useState<string | null>(null);
  const [goTo, setGoTo] = useState<CoordinatePair | null>(null);
  if (key !== seen) {
    setSeen(key);
    if (pair && key !== picked) setGoTo(pair);
  }

  const pick = (point: CoordinatePair) => {
    const typed = pairInputs(point);
    setPicked(pairKey(coordinatePair(typed.lat, typed.lng)));
    setLat(typed.lat);
    setLng(typed.lng);
  };

  const hasPrecisionInputs = !!setConfidence || !!setRadiusM;

  return (
    <EventLocation
      field={
        <>
          <FieldLabel {...EVENT_FIELDS.coordinates} invalid={invalid} />
          <CoordinateInputs lat={lat} setLat={setLat} lng={lng} setLng={setLng} invalid={invalid} />
        </>
      }
      rows={
        hasPrecisionInputs ? (
          <div className="grid grid-cols-2 gap-3 p-4">
            {setConfidence && (
              <div className="space-y-1.5">
                <FieldLabel label="Confidence" htmlFor="location_confidence" />
                <Select
                  id="location_confidence"
                  aria-label="Location confidence"
                  value={confidence ?? ""}
                  onChange={(e) =>
                    setConfidence((e.target.value || null) as OsaConfidence | null)
                  }
                >
                  <option value="">Not set</option>
                  {OSA_CONFIDENCES.map((level) => (
                    <option key={level} value={level}>
                      {CONFIDENCE_LABELS[level]}
                    </option>
                  ))}
                </Select>
              </div>
            )}
            {setRadiusM && (
              <div className="space-y-1.5">
                <FieldLabel label="Radius (m)" htmlFor="location_radius_m" />
                <Input
                  id="location_radius_m"
                  type="number"
                  min="0"
                  step="any"
                  inputMode="decimal"
                  value={radiusM}
                  onChange={(e) => setRadiusM(e.target.value)}
                  placeholder="250"
                />
              </div>
            )}
          </div>
        ) : undefined
      }
      map={
        <PointMap
          point={pair}
          footprint={footprint}
          proofPoints={proofPoints}
          onPick={pick}
          goTo={goTo}
        />
      }
    />
  );
}
