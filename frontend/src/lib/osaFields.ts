import type { PillTone } from "@/components/ui/Pill";
import { pointsBounds } from "@/components/map/bounds";
import type { MapPoint } from "@/types";
import type { components } from "./api-types";
import type { CoordinatePair } from "./coordinates";
import { formatDistance, hhmm } from "./format";
import type { MapBounds } from "./viewport";

type OsaConfidence = NonNullable<components["schemas"]["EventRead"]["location_confidence"]>;
export type LocationFootprint = NonNullable<components["schemas"]["EventRead"]["location_footprint"]>;
type EventTime = components["schemas"]["EventTimeRead"];
type TimeRole = EventTime["role"];
export type EventProofPoint = components["schemas"]["EventProofPointRead"];
type ProofPointRole = EventProofPoint["role"];
export type OsaOrigin = components["schemas"]["OsaOrigin"];
export type OsaWithdrawn = components["schemas"]["OsaWithdrawn"];

/** Keyed by the generated union, so a new confidence level fails the type-check. */
export const CONFIDENCE_LABELS: Record<OsaConfidence, string> = {
  certain: "Certain",
  probable: "Probable",
  possible: "Possible",
  refuted: "Refuted",
};

/** Pill tone per OSA confidence level: Refuted stands out in danger red, Possible in amber. */
export const CONFIDENCE_TONES: Record<OsaConfidence, PillTone> = {
  certain: "neutral",
  probable: "neutral",
  possible: "warning",
  refuted: "danger",
};

export const TIME_ROLE_LABELS: Record<TimeRole, string> = {
  occurred: "Occurred",
  observed: "Observed",
  valid: "Valid",
};

export const PROOF_POINT_ROLE_LABELS: Record<ProofPointRole, string> = {
  landmark: "Landmark",
  candidate: "Candidate",
  camera: "Camera",
};

export function wikidataTopicUrl(qid: string): string {
  return `https://www.wikidata.org/wiki/${encodeURIComponent(qid)}`;
}

export function formatRadius(metres: number): string {
  return `±${formatDistance(metres)}`;
}

/** Mirrors backend `schemas/osa.time_value_from_occurred`; change both. */
function timeValueFromOccurred(
  occurredDate: string | null | undefined,
  occurredTime: string | null | undefined,
): string | null {
  if (!occurredDate) return null;
  if (!occurredTime) return occurredDate;
  const parts = occurredTime.split(":");
  const sec = parts[2] ? parts[2].slice(0, 2) : "00";
  return `${occurredDate}T${hhmm(occurredTime)}:${sec}Z`;
}

/** Whether `entry` merely duplicates the primary `occurred_date`/`occurred_time` row with no
 *  additional role, confidence, source attribution, interval, or uncertainty marker. */
function isPrimaryOccurredMirror(
  entry: Pick<EventTime, "role" | "value" | "confidence" | "source_id">,
  primaryValue: string | null,
): boolean {
  return (
    primaryValue !== null &&
    entry.role === "occurred" &&
    entry.confidence === null &&
    entry.source_id === null &&
    entry.value === primaryValue
  );
}

/** Dated statements worth displaying beyond the primary `occurred_date` and `occurred_time` rows.
 *  Skips the first bare `occurred` mirror so a standard event prints zero extra lines. */
export function secondaryEventTimes(geo: {
  occurred_date: string | null;
  occurred_time: string | null;
  times?: EventTime[];
}): EventTime[] {
  const times = geo.times ?? [];
  if (times.length === 0) return [];
  const primaryValue = timeValueFromOccurred(geo.occurred_date, geo.occurred_time);
  let skippedPrimary = false;
  const result: EventTime[] = [];
  for (const entry of times) {
    if (!skippedPrimary && isPrimaryOccurredMirror(entry, primaryValue)) {
      skippedPrimary = true;
      continue;
    }
    result.push(entry);
  }
  return result;
}

function footprintPositions(footprint: LocationFootprint): [number, number][] {
  if (footprint.type === "Polygon") {
    return footprint.coordinates.flat();
  }
  return footprint.coordinates.flat(2);
}

/** Bounding box enclosing an event point, its footprint polygon(s), and proof points, or null when
 *  no overlay extends beyond the single event pin. */
export function locationOverlayBounds(
  point: CoordinatePair | null,
  footprint: LocationFootprint | null,
  proofPoints: readonly Pick<EventProofPoint, "lat" | "lng">[],
): MapBounds | null {
  if (!footprint && proofPoints.length === 0) return null;
  const pts: MapPoint[] = [];
  if (point) pts.push(["subject", point.lat, point.lng, null, "", 0]);
  if (footprint) {
    for (const [lng, lat] of footprintPositions(footprint)) {
      pts.push(["fp", lat, lng, null, "", 0]);
    }
  }
  for (const p of proofPoints) {
    pts.push(["pp", p.lat, p.lng, null, "", 0]);
  }
  return pointsBounds(pts);
}
