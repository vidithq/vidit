"use client";

import { useCallback, useId, useState } from "react";
import dynamic from "next/dynamic";

import { Button } from "@/components/ui/Button";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { GoToCoordinates } from "@/components/map/GoToCoordinates";
import { CoordinateInputs } from "@/components/records/CoordinateInputs";
import { LocationCard } from "@/components/records/LocationCard";
import type { DrawChange, DrawShapeMode } from "@/components/map/ZoneDrawMap";
import { cn } from "@/lib/cn";
import { coordinatePair, pairInputs, type CoordinatePair } from "@/lib/coordinates";
import type { Concept } from "@/lib/fieldHelp";
import { formatDistance } from "@/lib/format";
import {
  EMPTY_DRAW,
  MIN_ZONE_VERTICES,
  circleAreaKm2,
  drawRefusal,
  formatAreaKm2,
  removeVertex,
  zoneAreaKm2,
  type DrawState,
} from "@/lib/siteZone";
import type { Zone } from "@/lib/sites";
import type { MapBounds } from "@/lib/viewport";

const ZoneDrawMap = dynamic(() => import("@/components/map/ZoneDrawMap"), { ssr: false });

/** The steps **Undo** walks back. */
const UNDO_DEPTH = 50;

/** `point` is one exact position: the circle's center with no radius around it. */
export type ZoneShape = DrawShapeMode | "point";

const SHAPE_OPTIONS: SegmentedControlOption<ZoneShape>[] = [
  { value: "polygon", label: "Polygon" },
  { value: "circle", label: "Radius" },
];

export interface ZoneCircleEditorProps {
  lat: string;
  setLat: (v: string) => void;
  lng: string;
  setLng: (v: string) => void;
  radiusM: number;
  setRadiusM: (v: number) => void;
  minM: number;
  maxM: number;
  presets?: readonly number[];
}

/** The editor's state with its undo stack: every change but a drag step is one step back. */
export function useDrawHistory(initial: DrawState) {
  const [{ state, past }, setHistory] = useState({ state: initial, past: [] as DrawState[] });
  const change: DrawChange = useCallback((next, transient = false) => {
    setHistory((h) => ({
      state: next,
      past: transient ? h.past : [...h.past.slice(-UNDO_DEPTH + 1), h.state],
    }));
  }, []);
  const undo = useCallback(() => {
    setHistory((h) => {
      const previous = h.past.at(-1);
      return previous ? { state: previous, past: h.past.slice(0, -1) } : h;
    });
  }, []);
  return { state, change, undo, canUndo: past.length > 0 };
}

/**
 * Unified contour and radius area editor backed by a single MapLibre instance.
 * Keeps one compact toolbar above the map (shape switch, contextual tools, live size)
 * and one compact input strip below (coordinates or radius), matching `LocationPicker`.
 */
export function ZoneEditor({
  history,
  shape = "polygon",
  onShapeChange,
  circle,
  pointLabel,
  reference = null,
  onReset,
  bounds,
  center,
  invalid = false,
  label,
  subject = "site",
  maxAreaKm2,
}: {
  history: ReturnType<typeof useDrawHistory>;
  shape?: ZoneShape;
  onShapeChange?: (next: ZoneShape) => void;
  circle?: ZoneCircleEditorProps;
  /** Offers the `point` shape under this name. */
  pointLabel?: string;
  reference?: Zone | null;
  /** Restores the contour being redrawn. */
  onReset?: () => void;
  bounds?: MapBounds;
  center?: { lat: number; lng: number; zoom: number };
  /** A write attempt found an invalid shape: the frame turns red. */
  invalid?: boolean;
  /** The region's accessible name. */
  label: string;
  /** Noun used in the over-area validation message (e.g. `"site"` or `"search area"`). */
  subject?: string;
  /** Optional override for the maximum allowed polygon area in km2. */
  maxAreaKm2?: number;
  /** Kept for compatibility with site callers. */
  rowLabel?: string;
  /** Kept for compatibility with site callers. */
  rowConcept?: Concept | null;
}) {
  const radiusId = useId();
  const { state, change, undo, canUndo } = history;
  const [goTo, setGoTo] = useState<CoordinatePair | null>(null);
  const { vertices, closed, selected } = state;

  const isPoint = shape === "point" && circle !== undefined && pointLabel !== undefined;
  const isCircle = (shape === "circle" || isPoint) && circle !== undefined;
  const circlePair = circle ? coordinatePair(circle.lat, circle.lng) : null;
  const circleKey = circlePair ? `${circlePair.lat},${circlePair.lng}` : null;
  const [seenCircleKey, setSeenCircleKey] = useState(circleKey);
  const [pickedCircleKey, setPickedCircleKey] = useState<string | null>(null);

  if (circleKey !== seenCircleKey) {
    setSeenCircleKey(circleKey);
    if (circleKey !== pickedCircleKey) {
      if (pickedCircleKey !== null) setPickedCircleKey(null);
      if (circlePair && isCircle) setGoTo(circlePair);
    }
  }

  const pickCircleCenter = useCallback(
    (point: CoordinatePair) => {
      if (!circle) return;
      const typed = pairInputs(point);
      const parsed = coordinatePair(typed.lat, typed.lng);
      setPickedCircleKey(parsed ? `${parsed.lat},${parsed.lng}` : null);
      circle.setLat(typed.lat);
      circle.setLng(typed.lng);
    },
    [circle],
  );

  const refusal = isCircle ? null : drawRefusal(state, { subject, maxAreaKm2 });
  const canRemove = selected !== null && (!closed || vertices.length > MIN_ZONE_VERTICES);

  const readout = isCircle
    ? circlePair && !isPoint
      ? `${formatAreaKm2(circleAreaKm2(circle.radiusM))} · ${formatDistance(circle.radiusM)}`
      : null
    : closed
      ? `${formatAreaKm2(zoneAreaKm2(vertices))} · ${vertices.length} corners`
      : vertices.length > 0
        ? `${vertices.length} corners, not closed`
        : null;

  return (
    <LocationCard
      label={label}
      invalid={invalid || !!refusal}
      mapClassName="h-80 sm:h-96"
      header={
        <div
          role="toolbar"
          aria-label="Area tools"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-neutral-800 bg-neutral-900 px-2.5 py-1.5"
        >
          <div className="flex flex-wrap items-center gap-1">
            {circle && onShapeChange && (
              <div className="mr-1.5">
                <SegmentedControl<ZoneShape>
                  aria-label="Area shape"
                  options={
                    pointLabel
                      ? [...SHAPE_OPTIONS, { value: "point", label: pointLabel }]
                      : SHAPE_OPTIONS
                  }
                  value={shape}
                  onChange={onShapeChange}
                />
              </div>
            )}

            {!isCircle ? (
              <>
                {canUndo && (
                  <Button action="undo" variant="ghost" onClick={undo}>
                    Undo
                  </Button>
                )}
                {closed ? (
                  canRemove && (
                    <Button
                      action="remove"
                      variant="ghost"
                      onClick={() => selected !== null && change(removeVertex(state, selected))}
                    >
                      Remove corner
                    </Button>
                  )
                ) : (
                  vertices.length >= MIN_ZONE_VERTICES && (
                    <Button
                      action="accept"
                      variant="ghost"
                      onClick={() => change({ ...state, closed: true, selected: null })}
                    >
                      Close
                    </Button>
                  )
                )}
                {vertices.length > 0 && (
                  <Button action="remove" variant="ghost" onClick={() => change(EMPTY_DRAW)}>
                    Clear
                  </Button>
                )}
                {onReset && (
                  <Button action="revert" variant="ghost" onClick={onReset}>
                    Reset
                  </Button>
                )}
              </>
            ) : (
              circlePair !== null && (
                <Button
                  action="remove"
                  variant="ghost"
                  onClick={() => {
                    circle.setLat("");
                    circle.setLng("");
                  }}
                >
                  Clear
                </Button>
              )
            )}
          </div>

          {readout && (
            <span
              className={cn(
                "px-1.5 font-mono text-xs",
                refusal || invalid ? "text-red-400" : "text-neutral-300",
              )}
            >
              {readout}
            </span>
          )}
        </div>
      }
      map={
        <ZoneDrawMap
          shapeMode={isCircle ? "circle" : "polygon"}
          state={state}
          onChange={change}
          circle={
            circle
              ? {
                  center: circlePair,
                  radiusM: isPoint ? 0 : circle.radiusM,
                  onPickCenter: pickCircleCenter,
                }
              : undefined
          }
          reference={reference}
          bounds={bounds}
          center={center}
          goTo={goTo}
        />
      }
      field={
        isCircle ? (
          <div className="space-y-3">
            <GoToCoordinates
              onGo={(pair) => {
                pickCircleCenter(pair);
                setGoTo({ ...pair });
              }}
            />
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:items-end">
              <div className="space-y-1.5">
                <FieldLabel label={isPoint ? "Coordinates" : "Center coordinates"} />
                <CoordinateInputs
                  lat={circle.lat}
                  setLat={circle.setLat}
                  lng={circle.lng}
                  setLng={circle.setLng}
                  idPrefix="zone-radius-"
                />
              </div>
              {!isPoint && (
                <div className="space-y-2 pb-1">
                  <div className="flex items-center justify-between gap-2">
                    <FieldLabel label="Radius" htmlFor={radiusId} />
                    <span className="font-mono text-xs text-neutral-200">
                      {formatDistance(circle.radiusM)}
                    </span>
                  </div>
                  <input
                    id={radiusId}
                    type="range"
                    min={circle.minM}
                    max={circle.maxM}
                    step={(circle.radiusM - circle.minM) % 250 === 0 ? 250 : "any"}
                    value={circle.radiusM}
                    onChange={(e) => circle.setRadiusM(Number(e.target.value))}
                    className="w-full cursor-pointer accent-orange-500"
                  />
                </div>
              )}
            </div>
          </div>
        ) : (
          <GoToCoordinates onGo={(pair) => setGoTo({ ...pair })} />
        )
      }
      below={
        refusal && (
          <div className="px-4 py-2">
            <FieldError alert>{refusal}</FieldError>
          </div>
        )
      }
    />
  );
}
