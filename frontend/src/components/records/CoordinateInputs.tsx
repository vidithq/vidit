"use client";

import { useId, type ClipboardEvent } from "react";

import { CoordinateActions } from "@/components/records/CoordinateActions";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Input } from "@/components/ui/Input";
import { coordinatePair, pairProblem, parsePastedCoordinates } from "@/lib/coordinates";

const FIELD_PADDING = "font-mono tracking-tight px-1.5";

interface CoordinateInputsProps {
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  invalid?: boolean;
  idPrefix?: string;
  required?: boolean;
}

export function CoordinateInputs({
  lat,
  setLat,
  lng,
  setLng,
  invalid = false,
  idPrefix = "",
  required = true,
}: CoordinateInputsProps) {
  const latId = `${idPrefix}lat`;
  const lngId = `${idPrefix}lng`;
  const errorId = useId();

  const onPastePair = (e: ClipboardEvent<HTMLInputElement>) => {
    const pair = parsePastedCoordinates(e.clipboardData.getData("text"));
    if (pair === null) return;
    e.preventDefault();
    setLat(String(pair.lat));
    setLng(String(pair.lng));
  };

  const pair = coordinatePair(lat, lng);
  const problem = pair ? null : pairProblem(lat, lng);
  const shown = problem && (!problem.missing || (!required && problem.half !== null)) ? problem : null;
  const describedBy = (half: "lat" | "lng") => (shown?.half === half ? errorId : undefined);

  return (
    <div className="space-y-1.5">
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-1.5">
        <div>
          <Input
            id={latId}
            type="text"
            required={required}
            value={lat}
            onChange={(e) => setLat(e.target.value)}
            onPaste={onPastePair}
            aria-label="Latitude"
            placeholder="48.015883"
            className={FIELD_PADDING}
            invalid={invalid || shown?.half === "lat"}
            aria-describedby={describedBy("lat")}
          />
        </div>
        <div>
          <Input
            id={lngId}
            type="text"
            required={required}
            value={lng}
            onChange={(e) => setLng(e.target.value)}
            onPaste={onPastePair}
            aria-label="Longitude"
            placeholder="37.802411"
            className={FIELD_PADDING}
            invalid={invalid || shown?.half === "lng"}
            aria-describedby={describedBy("lng")}
          />
        </div>
        <div>
          <CoordinateActions
            lat={pair?.lat ?? null}
            lng={pair?.lng ?? null}
            problem={problem?.message}
          />
        </div>
      </div>
      <FieldError id={errorId}>
        {shown &&
          (required
            ? shown.message
            : `${shown.message} Until the pair is complete or both fields are empty, the position is not saved.`)}
      </FieldError>
    </div>
  );
}
