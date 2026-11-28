import type { PillTone } from "@/components/ui/Pill";
import { pointsBounds } from "@/components/map/bounds";
import type { MapPoint } from "@/types";
import type { components } from "./api-types";
import { coordinatePair, type CoordinatePair } from "./coordinates";
import { formatDistance, hhmm } from "./format";
import type { MapBounds } from "./viewport";

export type OsaConfidence = NonNullable<components["schemas"]["EventRead"]["location_confidence"]>;
export type LocationFootprint = NonNullable<components["schemas"]["EventRead"]["location_footprint"]>;
export type EventTime = components["schemas"]["EventTimeRead"];
export type EventTimeCreate = components["schemas"]["EventTimeCreate"];
export type TimeRole = EventTime["role"];
export type EventProofPoint = components["schemas"]["EventProofPointRead"];
export type EventProofPointCreate = components["schemas"]["EventProofPointCreate"];
export type ProofPointRole = EventProofPoint["role"];
export type OsaOrigin = components["schemas"]["OsaOrigin"];
export type OsaWithdrawn = components["schemas"]["OsaWithdrawn"];

/** Keyed by the generated union, so a new confidence level fails the type-check. */
export const CONFIDENCE_LABELS: Record<OsaConfidence, string> = {
  certain: "Certain",
  probable: "Probable",
  possible: "Possible",
  refuted: "Refuted",
};

export const OSA_CONFIDENCES = Object.keys(CONFIDENCE_LABELS) as OsaConfidence[];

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

export const TIME_ROLES = Object.keys(TIME_ROLE_LABELS) as TimeRole[];

export const PROOF_POINT_ROLE_LABELS: Record<ProofPointRole, string> = {
  landmark: "Landmark",
  candidate: "Candidate",
  camera: "Camera",
};

export const PROOF_POINT_ROLES = Object.keys(PROOF_POINT_ROLE_LABELS) as ProofPointRole[];

/** Mirrors backend `schemas/osa.OSA_TOPIC_PATTERN`; change both. */
const OSA_TOPIC_RE = /^Q[1-9][0-9]*$/;

export function isOsaTopic(value: string): boolean {
  return OSA_TOPIC_RE.test(value.trim());
}

export function normalizeOsaTopic(raw: string): string {
  const trimmed = raw.trim();
  return trimmed.startsWith("q") ? `Q${trimmed.slice(1)}` : trimmed;
}

export function wikidataTopicUrl(qid: string): string {
  return `https://www.wikidata.org/wiki/${encodeURIComponent(qid)}`;
}

export function formatRadius(metres: number): string {
  return `±${formatDistance(metres)}`;
}

/** Strict positive radius parser; blank or non-positive returns null. */
export function parsePositiveRadius(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const n = Number(trimmed);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Mirrors backend `schemas/osa.time_value_from_occurred`; change both. */
export function timeValueFromOccurred(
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

/** Editable draft row for one additional OSA dated statement. */
export interface EventTimeDraft {
  key: string;
  role: TimeRole;
  value: string;
  confidence: OsaConfidence | null;
  /** 0-based source index for `observed` statements, or null. */
  sourceIndex: number | null;
}

let draftCounter = 0;
const nextDraftKey = (prefix: string) => `${prefix}-${++draftCounter}`;

export function newTimeDraft(): EventTimeDraft {
  return {
    key: nextDraftKey("time"),
    role: "occurred",
    value: "",
    confidence: null,
    sourceIndex: null,
  };
}

export function timeDraftsFrom(
  geo: {
    occurred_date: string | null;
    occurred_time: string | null;
    times?: EventTime[];
  },
  sources: readonly { id: string }[],
): EventTimeDraft[] {
  const indexById = new Map(sources.map((s, idx) => [s.id, idx]));
  return secondaryEventTimes(geo).map((entry) => ({
    key: nextDraftKey("time"),
    role: entry.role,
    value: entry.value,
    confidence: entry.confidence,
    sourceIndex: entry.source_id !== null ? (indexById.get(entry.source_id) ?? null) : null,
  }));
}

/** Combine primary `occurred_date`/`occurred_time` with edited additional `times` drafts. */
export function buildEventTimesPayload(
  occurredDate: string,
  occurredTime: string,
  drafts: readonly EventTimeDraft[],
  sourceCount: number,
): EventTimeCreate[] {
  const entries: EventTimeCreate[] = [];
  const primary = timeValueFromOccurred(occurredDate || null, occurredTime || null);
  const validDrafts = drafts
    .map((d) => ({ ...d, value: d.value.trim() }))
    .filter((d) => d.value.length > 0);
  const hasOccurredDraft = validDrafts.some((d) => d.role === "occurred");
  if (primary && (!hasOccurredDraft || validDrafts[0]?.role !== "occurred")) {
    entries.push({ role: "occurred", value: primary });
  }
  for (const d of validDrafts) {
    const resolvedSourceIndex =
      d.role === "observed"
        ? d.sourceIndex !== null && d.sourceIndex < sourceCount
          ? d.sourceIndex
          : sourceCount > 0
            ? 0
            : null
        : d.sourceIndex !== null && d.sourceIndex < sourceCount
          ? d.sourceIndex
          : null;
    entries.push({
      role: d.role,
      value: d.value,
      ...(d.confidence ? { confidence: d.confidence } : {}),
      ...(resolvedSourceIndex !== null ? { source_index: resolvedSourceIndex } : {}),
    });
  }
  return entries;
}

/** Editable draft row for one OSA proof point. */
export interface ProofPointDraft {
  key: string;
  role: ProofPointRole;
  label: string;
  lat: string;
  lng: string;
  confidence: OsaConfidence | null;
  /** 0-based source index for `camera` proof points, or null. */
  sourceIndex: number | null;
}

export function newProofPointDraft(): ProofPointDraft {
  return {
    key: nextDraftKey("pp"),
    role: "landmark",
    label: "",
    lat: "",
    lng: "",
    confidence: null,
    sourceIndex: null,
  };
}

export function proofPointDraftsFrom(
  points: readonly EventProofPoint[] | undefined,
  sources: readonly { id: string }[],
): ProofPointDraft[] {
  if (!points || points.length === 0) return [];
  const indexById = new Map(sources.map((s, idx) => [s.id, idx]));
  return points.map((p) => ({
    key: nextDraftKey("pp"),
    role: p.role,
    label: p.label ?? "",
    lat: String(p.lat),
    lng: String(p.lng),
    confidence: p.confidence,
    sourceIndex: p.source_id !== null ? (indexById.get(p.source_id) ?? null) : null,
  }));
}

export function buildProofPointsPayload(
  drafts: readonly ProofPointDraft[],
  sourceCount: number,
): EventProofPointCreate[] {
  const result: EventProofPointCreate[] = [];
  for (const d of drafts) {
    const pair = coordinatePair(d.lat, d.lng);
    if (!pair) continue;
    const resolvedSourceIndex =
      d.role === "camera"
        ? d.sourceIndex !== null && d.sourceIndex < sourceCount
          ? d.sourceIndex
          : sourceCount > 0
            ? 0
            : null
        : d.sourceIndex !== null && d.sourceIndex < sourceCount
          ? d.sourceIndex
          : null;
    if (d.role === "camera" && resolvedSourceIndex === null) continue;
    result.push({
      role: d.role,
      lat: pair.lat,
      lng: pair.lng,
      ...(d.label.trim() ? { label: d.label.trim() } : {}),
      ...(d.confidence ? { confidence: d.confidence } : {}),
      ...(resolvedSourceIndex !== null ? { source_index: resolvedSourceIndex } : {}),
    });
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
