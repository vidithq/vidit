import { apiFetch } from "./api";
import type { components, operations } from "@/lib/api-types";
import { archiveTooLarge } from "./archive";
import { readResponse } from "./errors";
import { appendEventFilterParams, type EventFilterParams } from "./search";
import { coordinatePair, parsePair, type CoordinatePair } from "./coordinates";
import { hhmm } from "./format";
import { proofHasImage } from "./proof";
import { snapshotProvider } from "./snapshots";
import {
  CAPTURE_DEVICES,
  isEvidenceRole,
  SOURCE_ROLES,
  type CaptureDevice,
  type Source,
  type SourceCreate,
  type SourceRole,
} from "./sources";
import {
  buildEventTimesPayload,
  buildProofPointsPayload,
  parsePositiveRadius,
  secondaryEventTimes,
  type EventProofPointCreate,
  type EventTimeCreate,
  type EventTimeDraft,
  type LocationFootprint,
  type OsaConfidence,
  type ProofPointDraft,
} from "./osaFields";
import type {
  ArchiveImportJob,
  ArchiveImportPresign,
  EventDetail,
  EventStatus,
  EventVersion,
  Media,
  TweetImportOutcome,
} from "@/types";
import type { FieldName } from "./fieldHelp";
import { withCursor } from "./pagination";
import { eventHref } from "./routes";
import {
  sameSet,
  versionEntries,
  versionEntry,
  type VersionedRecord,
  type VersionEntry,
  type VersionEntryRows,
  type VersionReader,
} from "./versions";
import { CLOSE_REASON_MAX_LEN, EVENT_TITLE_MAX_LEN, VERSION_NOTE_MAX_LEN } from "./api-constants";

/** A required field a create/edit form is still missing; `key` drives the in-form highlight. */
export type MissingFieldKey =
  | "title"
  | "coordinates"
  | "source_file"
  | "source_link"
  | "proof"
  | "proof_image"
  | "conflict_tag"
  | "site_effect";

export interface MissingField {
  key: MissingFieldKey;
  label: string;
}

/** Each event field's name and `?`, for the event page's rows and the forms' labels. The key
 *  order is the order the page reads them in: the title, the location, then the Details card. */
export const EVENT_FIELDS = {
  title: { label: "Title", concept: "title" },
  coordinates: { label: "Coordinates", concept: "coordinates" },
  status: { label: "Status", concept: "status" },
  close_reason: { label: "Reason" },
  closed_at: { label: "Closed" },
  occurred_date: { label: "Event date", concept: "occurred_date" },
  occurred_time: { label: "Event time", concept: "occurred_time" },
  created_at: { label: "Added", concept: "added" },
  detected_from: { label: "Detected from", concept: "detected_from" },
  conflicts: { label: "Conflict", concept: "conflict" },
  tags: { label: "Tags" },
  requested_by: { label: "Requested by", concept: "requested_by" },
} as const satisfies Record<string, FieldName>;

/** One label per field key, read by the validators. */
const FIELD_LABELS: Record<MissingFieldKey, string> = {
  title: EVENT_FIELDS.title.label,
  coordinates: EVENT_FIELDS.coordinates.label,
  source_file: "Source file",
  source_link: "Source URL",
  proof: "Proof",
  proof_image: "Proof image",
  conflict_tag: EVENT_FIELDS.conflicts.label,
  site_effect: "Effect at a linked site",
};

export { CLOSE_REASON_MAX_LEN, EVENT_TITLE_MAX_LEN, VERSION_NOTE_MAX_LEN };

/** Below the backend default (`per_page=20`, max 100) so row previews load faster. */
const DETECTIONS_PER_PAGE = 10;

/** Detections loaded per review session, stepped through locally so a published row
 *  leaving the queue can't shift the position. The backend caps lists at 100 rows. */
const DETECTIONS_REVIEW_QUEUE = 100;

export type DetectionReadiness = NonNullable<
  NonNullable<
    operations["list_detections_api_v1_events_detections_get"]["parameters"]["query"]
  >["readiness"]
>;

/** Shape of `GET /events/detections`. `total` counts the set `readiness` selected;
 *  `ready_total` and `incomplete_total` count the whole queue under any filter. */
export type PaginatedEventDetails = Omit<
  components["schemas"]["PaginatedEventDetails"],
  "items"
> & { items: EventDetail[] };

export function detectionsPath(
  page = 1,
  perPage = DETECTIONS_PER_PAGE,
  readiness: DetectionReadiness = "all",
): string {
  return `/events/detections?page=${page}&per_page=${perPage}&readiness=${readiness}`;
}

export function detectionsReviewPath(readiness: DetectionReadiness = "all"): string {
  return detectionsPath(1, DETECTIONS_REVIEW_QUEUE, readiness);
}

type EventView = NonNullable<
  NonNullable<operations["list_events_api_v1_events_get"]["parameters"]["query"]>["view"]
>;

/** The filter set of `GET /events`, plus its view, order and page. */
interface EventListParams extends EventFilterParams {
  view?: EventView;
  sort?: EventListSort;
  limit?: number;
  /** Cursor of the next page, from a `Link: rel="next"` header. */
  cursor?: string | null;
}

/** `GET /events?sort=`: `created_at` descending (`newest`, the server default) or ascending. */
export type EventListSort = NonNullable<
  NonNullable<operations["list_events_api_v1_events_get"]["parameters"]["query"]>["sort"]
>;

/** Build the `GET /events` query. The response caps at 100 rows; read further with the
 *  previous page's `cursor`. */
export function eventListPath(params: EventListParams = {}): string {
  const search = new URLSearchParams();
  if (params.view) search.set("view", params.view);
  appendEventFilterParams(search, params);
  if (params.sort) search.set("sort", params.sort);
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  if (params.cursor) search.set("cursor", params.cursor);
  const qs = search.toString();
  return `/events${qs ? `?${qs}` : ""}`;
}

/** Optional subject-coordinate guess. Both-or-neither: a lone half is dropped, a non-numeric
 *  pair clears it. */
export function parseGuessCoords(
  latStr: string,
  lngStr: string
): CoordinatePair | Record<string, never> {
  return parsePair(latStr, lngStr) ?? {};
}

/** The fields every event write posts: the whole row state, its sources included. */
export interface EventWriteInput {
  title: string;
  /** The subject point; both halves or neither. Required on a geolocation write. */
  lat?: number;
  lng?: number;
  /** Optional OSA 0.3.0 location metadata. */
  location_confidence?: OsaConfidence | null;
  location_radius_m?: number | null;
  location_footprint?: LocationFootprint | null;
  /** The whole source list, which replaces the stored one. */
  sources: SourceCreate[];
  /** ISO `YYYY-MM-DD`; omitted when unknown. */
  occurred_date?: string;
  /** Optional ISO `HH:MM`, UTC; omitted clears it. */
  occurred_time?: string;
  /** Optional OSA 0.3.0 dated statements; omitted preserves synced occurred statement. */
  times?: EventTimeCreate[];
  /** Proof HTML; inline images reference staged (`POST /uploads` with `purpose=proof`) or stored
   *  storage URLs. */
  proof?: string | null;
  /** Optional OSA 0.3.0 proof points; omitted preserves stored non-camera points. */
  proof_points?: EventProofPointCreate[];
  /** Optional Wikidata QIDs. */
  topics?: string[];
  /** Optional SPDX license identifier or http(s) URL. */
  license?: string | null;
  /** Replaces the tag set wholesale. */
  tag_ids: string[];
  /** Replaces the conflict set wholesale. */
  conflict_ids: string[];
}

/** The JSON body every event write posts. Source files and proof images stage first through
 *  `POST /uploads` and are referenced by `upload_id` or `storage_url`. */
function eventWriteBody(input: EventWriteInput) {
  const hasCoords = input.lat !== undefined && input.lng !== undefined;
  return {
    title: input.title,
    ...(hasCoords && { lat: input.lat, lng: input.lng }),
    ...(input.location_confidence !== undefined && {
      location_confidence: input.location_confidence,
    }),
    ...(input.location_radius_m !== undefined && {
      location_radius_m: input.location_radius_m,
    }),
    ...(input.location_footprint !== undefined && {
      location_footprint: input.location_footprint,
    }),
    sources: input.sources,
    ...(input.occurred_date && { occurred_date: input.occurred_date }),
    ...(input.occurred_time && { occurred_time: input.occurred_time }),
    ...(input.times !== undefined && { times: input.times }),
    ...(input.proof !== undefined && input.proof !== null && { proof: input.proof }),
    ...(input.proof_points !== undefined && { proof_points: input.proof_points }),
    ...(input.topics !== undefined && { topics: input.topics }),
    ...(input.license !== undefined && { license: input.license }),
    tag_ids: input.tag_ids,
    conflict_ids: input.conflict_ids,
  };
}

/** The analysts a publish invites to share the credit, by username. Only the two publishing
 *  writes take them. */
function geolocatorInvites(usernames?: string[]) {
  return usernames && usernames.length > 0
    ? { geolocator_invites: usernames.map((username) => ({ username })) }
    : {};
}

/** `POST /events/{id}/versions`: publishes a request or a detection (version 0 becomes version
 *  1) or corrects a published event, filing the superseded state as a version. `note` is the
 *  editor's words about the edit, stored on it. `version_no` is the version the form was loaded
 *  at: a row that moved past it answers 409 `version_mismatch`. `geolocator_invites` rides on a
 *  publish only. */
export function saveVersion(
  id: string,
  input: EventWriteInput & { note?: string; version_no: number; geolocator_invites?: string[] }
): Promise<EventDetail> {
  const note = input.note?.trim();
  return apiFetch<EventDetail>(`/events/${id}/versions`, {
    method: "POST",
    body: JSON.stringify({
      ...eventWriteBody(input),
      version_no: input.version_no,
      ...(note && { note }),
      ...geolocatorInvites(input.geolocator_invites),
    }),
  });
}

// Version history: reads behind /events/{id}/history and /vN.

/** Cursor is the previous page's `Link: rel="next"` value, `null` for the first. */
export function eventVersionsPath(id: string, cursor: string | null): string {
  return withCursor(`/events/${id}/versions`, cursor);
}

export function eventVersionPath(id: string, versionNo: number): string {
  return `/events/${id}/versions/${versionNo}`;
}

/** Past versions only; the current one keeps `/events/{id}`. */
export function eventVersionHref(id: string, versionNo: number): string {
  return `${eventHref(id)}/v${versionNo}`;
}

function eventHistoryHref(id: string): string {
  return `${eventHref(id)}/history`;
}

/** Whether the row was ever published, retraction included. Asking this instead of
 *  `status === "geolocated"` keeps history reachable after a retraction. */
export function hasPublishedRecord(
  geo: Pick<EventDetail, "status" | "before_closed_status">
): boolean {
  return (
    geo.status === "geolocated" ||
    (geo.status === "closed" && geo.before_closed_status === "geolocated")
  );
}

/** The oldest version the event's history holds: 0 when it has a version 0 (the request or the
 *  detection it was published from), else 1. */
export function firstVersion(geo: Pick<EventDetail, "version_zero">): number {
  return geo.version_zero ? 0 : 1;
}

/** What version 0 was: its name (the selector, the history, the banner), the status it reads
 *  with, the verb of its banner, and the field of the row that opened it, whom it credits. */
export const VERSION_ZERO_META: Record<
  NonNullable<EventDetail["version_zero"]>,
  { label: string; status: EventStatus; verb: string; credit: "requested_by" | "owner" }
> = {
  request: { label: "Request", status: "requested", verb: "asked", credit: "requested_by" },
  detection: { label: "Detection", status: "detected", verb: "imported", credit: "owner" },
};

/** A version's short name: version 0 is the request or the detection, any other `vN`. */
export function versionLabel(
  geo: Pick<EventDetail, "version_zero">,
  number: number
): string {
  if (number === 0 && geo.version_zero) return VERSION_ZERO_META[geo.version_zero].label;
  return `v${number}`;
}

/** One label per versioned field, in changed-list order. Keyed by the fields
 *  `services/versions.build_snapshot` files; `archives` is the sources' archived copies, named
 *  apart since a copy is recorded without changing what a source says. */
const VERSION_FIELD_LABELS = {
  title: EVENT_FIELDS.title.label,
  sources: "Sources",
  coords: EVENT_FIELDS.coordinates.label,
  location_confidence: "Confidence",
  location_radius_m: "Radius",
  location_footprint: "Footprint",
  occurred_date: EVENT_FIELDS.occurred_date.label,
  occurred_time: EVENT_FIELDS.occurred_time.label,
  times: "Times",
  conflicts: EVENT_FIELDS.conflicts.label,
  tags: EVENT_FIELDS.tags.label,
  topics: "Topics",
  license: "License",
  archives: "Archived copies",
  proof: "Proof",
  proof_points: "Proof points",
} as const;

const asString = (value: unknown, fallback: string): string =>
  typeof value === "string" ? value : fallback;

const asNullableString = (value: unknown): string | null =>
  typeof value === "string" ? value : null;

const asCoords = (value: unknown): EventDetail["coords"] => {
  if (value === null || typeof value !== "object") return null;
  const { lat, lng } = value as { lat?: unknown; lng?: unknown };
  return typeof lat === "number" && typeof lng === "number" ? { lat, lng } : null;
};

const asList = <T>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

const asMedia = (value: unknown): Media | null =>
  value !== null && typeof value === "object" && typeof (value as Media).storage_url === "string"
    ? (value as Media)
    : null;

// A snapshot keeps its tags in the order the write stored them; a live read serves them by name.
const byName = <T extends { name: string }>(tags: T[]): T[] =>
  [...tags].sort((a, b) => a.name.localeCompare(b.name));

/** One snapshot source (`services/versions.source_entry`) in the read shape. The snapshot keeps
 *  no id, so the position stands in. Its graphic flag is ratcheted against the live source
 *  showing the same file, since the file shown is the live object. */
function snapshotSource(
  entry: Record<string, unknown>,
  index: number,
  versionNo: number,
  liveGraphicFiles: ReadonlySet<string>
): Source {
  const media = asMedia(entry.media);
  const rawRole = entry.role ?? entry.level;
  const role: Source["role"] = SOURCE_ROLES.includes(rawRole as SourceRole)
    ? (rawRole as SourceRole)
    : null;
  const rawDevice = asNullableString(entry.capture_device ?? entry.kind);
  const captureDevice: Source["capture_device"] =
    rawDevice !== null && CAPTURE_DEVICES.includes(rawDevice as CaptureDevice)
      ? (rawDevice as CaptureDevice)
      : null;
  return {
    id: `v${versionNo}-${index}`,
    osa_id: asNullableString(entry.osa_id),
    title: asString(entry.title, ""),
    role,
    capture_device: captureDevice,
    captured_at: asNullableString(entry.captured_at),
    capture_position: asCoords(entry.capture_position),
    is_graphic:
      entry.is_graphic === true || (media !== null && liveGraphicFiles.has(media.storage_url)),
    publisher: (entry.publisher as Source["publisher"] | undefined) ?? null,
    license: asNullableString(entry.license),
    origin: (entry.origin as Source["origin"] | undefined) ?? null,
    links: asList<Record<string, unknown>>(entry.links).map((link) => {
      const snapshotUrl = asNullableString(link.snapshot_url);
      const storedProvider = asNullableString(link.archive_provider) as
        | NonNullable<Source["links"][number]["archived"]>["provider"]
        | null;
      const provider = storedProvider ?? (snapshotUrl ? snapshotProvider(snapshotUrl) : null);
      const precision = link.posted_at_precision === "day" ? "day" : "instant";
      return {
        url: asString(link.url, ""),
        posted_at: asNullableString(link.posted_at),
        posted_at_precision: precision,
        archived:
          snapshotUrl && provider
            ? {
                url: snapshotUrl,
                provider,
                archived_at: asNullableString(link.archived_at),
              }
            : null,
      };
    }),
    tags: byName(asList<Source["tags"][number]>(entry.tags)),
    media,
    // A version shows what it said, not what the provider check says today.
    warnings: [],
  };
}

/** One filed version as the event shape every surface renders.
 *  Sources are read from the snapshot alone, never the live row, so the changed-field list sees
 *  different values across an edit. Identity (id, owner, status, creation date) comes from the
 *  current row, except version 0, which reads as the open request or detection it was. A conflict resolves to the live row when its id still exists, else the stored
 *  name, so a version survives a rename or delete.
 *  The snapshot is untyped JSON, so every field is read defensively; a redacted `{}` snapshot
 *  maps to the current row's immutables and empty content. */
export function snapshotToEventView(
  current: EventDetail,
  version: EventVersion
): EventDetail {
  const snapshot = version.snapshot;
  const conflictsById = new Map(current.conflicts.map((c) => [c.id, c]));
  const liveGraphicFiles = new Set(
    current.sources.flatMap((s) => (s.is_graphic && s.media ? [s.media.storage_url] : []))
  );
  const sources = asList<Record<string, unknown>>(snapshot.sources).map((entry, index) =>
    snapshotSource(entry, index, version.version_no, liveGraphicFiles)
  );
  return {
    ...current,
    version_no: version.version_no,
    sources,
    is_graphic: sources.some((s) => s.is_graphic),
    // As the server picks it: the first source file, else the first proof image.
    thumbnail:
      sources.find((s) => s.media)?.media ??
      asList<unknown>(snapshot.proof_media).map(asMedia).find((m) => m !== null) ??
      null,
    title: asString(snapshot.title, current.title),
    coords: asCoords(snapshot.coords),
    location_confidence: (snapshot.location_confidence as EventDetail["location_confidence"]) ?? null,
    location_radius_m: typeof snapshot.location_radius_m === "number" ? snapshot.location_radius_m : null,
    location_footprint: (snapshot.location_footprint as EventDetail["location_footprint"]) ?? null,
    occurred_date: asNullableString(snapshot.occurred_date),
    occurred_time: asNullableString(snapshot.occurred_time),
    times: asList<NonNullable<EventDetail["times"]>[number]>(snapshot.times),
    proof_points: asList<NonNullable<EventDetail["proof_points"]>[number]>(snapshot.proof_points),
    topics: asList<string>(snapshot.topics),
    license: asNullableString(snapshot.license),
    origin: (snapshot.origin as EventDetail["origin"]) ?? null,
    withdrawn: (snapshot.withdrawn as EventDetail["withdrawn"]) ?? null,
    osa_id: asNullableString(snapshot.osa_id),
    tags: byName(asList<EventDetail["tags"][number]>(snapshot.tags)),
    conflicts: asList<{ id: string; name: string }>(snapshot.conflicts).map(
      (stored) =>
        conflictsById.get(stored.id) ?? {
          id: stored.id,
          name: stored.name,
          is_ongoing: false,
          start_year: null,
          end_year: null,
          tier: null,
          wikidata_id: null,
        }
    ),
    proof: (snapshot.proof as string | null | undefined) ?? null,
    // Version 0 is the request or the detection as it stood before the publish.
    ...(version.version_no === 0 && current.version_zero
      ? {
          status: VERSION_ZERO_META[current.version_zero].status,
          before_closed_status: null,
          closed_at: null,
          close_reason: null,
        }
      : {}),
  };
}

/** Same moment whatever the spelling (`+00:00` vs `Z`); unparseable values stay as written. */
function instantKey(value: string | null): string | null {
  if (value === null) return null;
  const parsed = Date.parse(value);
  return isNaN(parsed) ? value : String(parsed);
}

const sameCoords = (
  a: EventDetail["coords"],
  b: EventDetail["coords"]
): boolean => (a === null || b === null ? a === b : a.lat === b.lat && a.lng === b.lng);

/** Same time to the minute: the API serves `HH:MM:SS`, the time input holds `HH:MM`. */
const sameTime = (a: string | null, b: string | null): boolean =>
  (a === null ? null : hhmm(a)) === (b === null ? null : hhmm(b));

/** Each source as a comparable value, archived copies left out. The file compares by its stored
 *  object, so a copied file reads the same as the one it copies. */
const sourceKeys = (view: EventDetail): string[] =>
  view.sources.map((s) =>
    JSON.stringify([
      s.title,
      s.role,
      s.capture_device,
      instantKey(s.captured_at),
      s.capture_position ? [s.capture_position.lat, s.capture_position.lng] : null,
      s.is_graphic,
      s.publisher ? [s.publisher.name, s.publisher.platform ?? null, s.publisher.url ?? null] : null,
      s.license ?? null,
      s.links.map((l) => `${l.url} ${instantKey(l.posted_at)} ${l.posted_at_precision}`).sort(),
      s.tags.map((t) => t.id).sort(),
      s.media?.storage_url ?? null,
      s.media?.credit ?? null,
      s.media?.license ?? null,
    ])
  );

/** A version's archived copies as comparable (link, snapshot) pairs; the snapshot host implies
 *  the provider. */
const archivedPairs = (view: EventDetail): string[] =>
  view.sources.flatMap((s) =>
    s.links.flatMap((l) => (l.archived ? [`${l.url} ${l.archived.url}`] : []))
  );

const timeKeys = (view: EventDetail): string[] =>
  (view.times ?? []).map((t) =>
    JSON.stringify([t.role, t.value, t.confidence ?? null, t.source_id ?? null]),
  );

const proofPointKeys = (view: EventDetail): string[] =>
  (view.proof_points ?? []).map((p) =>
    JSON.stringify([p.role, p.lat, p.lng, p.label ?? null, p.confidence ?? null, p.source_id ?? null]),
  );

/** Labels of the versioned fields that differ between a version and the one before it,
 *  computed client side from two adjacent views. Tags and conflicts compare by id, as
 *  sets; sources as a set of values. Inline images are not their own entry (they live in the
 *  proof). Archived copies compare as (link, snapshot) pairs. */
export function changedFields(version: EventDetail, previous: EventDetail): string[] {
  const ids = (rows: readonly { id: string }[]) => rows.map((row) => row.id);
  const changed: string[] = [];
  const flag = (label: string, differs: boolean) => {
    if (differs) changed.push(label);
  };
  flag(VERSION_FIELD_LABELS.title, version.title !== previous.title);
  flag(VERSION_FIELD_LABELS.sources, !sameSet(sourceKeys(version), sourceKeys(previous)));
  flag(VERSION_FIELD_LABELS.coords, !sameCoords(version.coords, previous.coords));
  flag(
    VERSION_FIELD_LABELS.location_confidence,
    (version.location_confidence ?? null) !== (previous.location_confidence ?? null),
  );
  flag(
    VERSION_FIELD_LABELS.location_radius_m,
    (version.location_radius_m ?? null) !== (previous.location_radius_m ?? null),
  );
  flag(
    VERSION_FIELD_LABELS.location_footprint,
    JSON.stringify(version.location_footprint ?? null) !==
      JSON.stringify(previous.location_footprint ?? null),
  );
  flag(VERSION_FIELD_LABELS.occurred_date, version.occurred_date !== previous.occurred_date);
  flag(
    VERSION_FIELD_LABELS.occurred_time,
    !sameTime(version.occurred_time, previous.occurred_time)
  );
  flag(VERSION_FIELD_LABELS.times, !sameSet(timeKeys(version), timeKeys(previous)));
  flag(
    VERSION_FIELD_LABELS.conflicts,
    !sameSet(ids(version.conflicts), ids(previous.conflicts))
  );
  flag(VERSION_FIELD_LABELS.tags, !sameSet(ids(version.tags), ids(previous.tags)));
  flag(
    VERSION_FIELD_LABELS.topics,
    !sameSet(version.topics ?? [], previous.topics ?? []),
  );
  flag(VERSION_FIELD_LABELS.license, (version.license ?? null) !== (previous.license ?? null));
  flag(
    VERSION_FIELD_LABELS.archives,
    !sameSet(archivedPairs(version), archivedPairs(previous))
  );
  flag(
    VERSION_FIELD_LABELS.proof,
    (version.proof ?? null) !== (previous.proof ?? null)
  );
  flag(
    VERSION_FIELD_LABELS.proof_points,
    !sameSet(proofPointKeys(version), proofPointKeys(previous)),
  );
  return changed;
}

/** The edit form's state as the strings its inputs carry (typed values, not posted values). */
export interface EventVersionFormState {
  title: string;
  /** Whether the posted source list would differ from the stored one (`sourcesChanged`). */
  sourcesMoved: boolean;
  lat: string;
  lng: string;
  locationConfidence?: OsaConfidence | null;
  locationRadiusM?: string;
  locationFootprint?: LocationFootprint | null;
  eventDate: string;
  eventTime: string;
  extraTimes?: EventTimeDraft[];
  proof: string | null;
  proofPoints?: ProofPointDraft[];
  topics?: string[];
  license?: string;
  tagIds: string[];
  conflictIds: string[];
  sourceCount?: number;
}

/** Whether saving would file a version that differs from the one on screen. The server
 *  refuses the same edit with `nothing_changed` and is the authority (the row may have
 *  moved). Delegates to `changedFields` over a candidate built from the form, except the
 *  sources, which the caller compares (`sourcesChanged`): an upload has no stored value yet. */
export function hasVersionChanges(
  geo: EventDetail,
  state: EventVersionFormState
): boolean {
  if (state.sourcesMoved) return true;
  const sourceCount = state.sourceCount ?? geo.sources.length;
  const sourceIdAt = (idx: number | null | undefined) =>
    idx !== null && idx !== undefined ? (geo.sources[idx]?.id ?? null) : null;
  const hasExtraTimes =
    state.extraTimes !== undefined &&
    (state.extraTimes.some((t) => t.value.trim().length > 0) ||
      secondaryEventTimes(geo).length > 0);
  const candidateTimes = hasExtraTimes
    ? buildEventTimesPayload(state.eventDate, state.eventTime, state.extraTimes!, sourceCount).map(
        (t, i) => ({
          id: `cand-t-${i}`,
          role: t.role,
          value: t.value,
          confidence: t.confidence ?? null,
          source_id: t.source_id ?? sourceIdAt(t.source_index),
        }),
      )
    : geo.times;
  const hasProofPointEdits =
    state.proofPoints !== undefined &&
    (state.proofPoints.length > 0 || (geo.proof_points?.length ?? 0) > 0);
  const candidateProofPoints = hasProofPointEdits
    ? buildProofPointsPayload(state.proofPoints!, sourceCount).map((p, i) => ({
        id: `cand-pp-${i}`,
        role: p.role,
        lat: p.lat,
        lng: p.lng,
        label: p.label ?? null,
        confidence: p.confidence ?? null,
        source_id: p.source_id ?? sourceIdAt(p.source_index),
      }))
    : geo.proof_points;
  const candidate: EventDetail = {
    ...geo,
    title: state.title.trim(),
    coords: parsePair(state.lat, state.lng),
    location_confidence:
      state.locationConfidence !== undefined
        ? state.locationConfidence
        : (geo.location_confidence ?? null),
    location_radius_m:
      state.locationRadiusM !== undefined
        ? parsePositiveRadius(state.locationRadiusM)
        : (geo.location_radius_m ?? null),
    location_footprint:
      state.locationFootprint !== undefined
        ? state.locationFootprint
        : (geo.location_footprint ?? null),
    occurred_date: state.eventDate || null,
    occurred_time: state.eventTime || null,
    times: candidateTimes,
    proof_points: candidateProofPoints,
    topics: state.topics !== undefined ? state.topics : (geo.topics ?? []),
    license: state.license !== undefined ? state.license.trim() || null : (geo.license ?? null),
    // Only the ids are compared, so the rest of each row is the loaded one.
    tags: state.tagIds.map((id) => ({ id })) as EventDetail["tags"],
    conflicts: state.conflictIds.map((id) => ({ id })) as EventDetail["conflicts"],
    proof: state.proof,
  };
  return changedFields(candidate, geo).length > 0;
}

/** Word for word the sentence `services/events.save_version` raises with
 *  `nothing_changed`; the form prefers the server's message when it has one. */
export const nothingChangedMessage = (versionNo: number): string =>
  `Nothing changed since version ${versionNo}.`;

export type EventVersionEntry = VersionEntry<EventDetail>;

/** How an event reads its version rows. Version 0 was opened, not edited: it takes the
 *  requester (or the owner, for a detection) and `created_at`. Version 1 without a version 0
 *  takes the publisher and `geolocated_at` (not `created_at`, which is when the record was
 *  opened). Any other version with no producing row states neither byline nor date rather
 *  than crediting the publication. */
function eventVersionReader(current: EventDetail): VersionReader<EventDetail, EventVersion> {
  return {
    first: firstVersion(current),
    viewOf: (row) => (row.redacted ? null : snapshotToEventView(current, row)),
    origin: (number) =>
      number === 0
        ? {
            editor:
              current[current.version_zero ? VERSION_ZERO_META[current.version_zero].credit : "owner"],
            createdAt: current.created_at,
          }
        : number === 1 && !current.version_zero
          ? { editor: current.owner, createdAt: current.geolocated_at }
          : { editor: null, createdAt: null },
    changedFields,
  };
}

export function eventVersion(
  current: EventDetail,
  number: number,
  rows: VersionEntryRows<EventDetail, EventVersion> = {}
): EventVersionEntry {
  return versionEntry(current, number, rows, eventVersionReader(current));
}

export function eventVersions(
  current: EventDetail,
  rows: EventVersion[],
  hasMore = false
): EventVersionEntry[] {
  return versionEntries(current, rows, hasMore, eventVersionReader(current));
}

/** The event as the version selector, the history rows and the banner address it. */
export function eventVersioned(
  geo: Pick<EventDetail, "id" | "version_no" | "version_zero">
): VersionedRecord {
  return {
    latest: geo.version_no,
    first: firstVersion(geo),
    label: (number) => versionLabel(geo, number),
    href: (number) =>
      number === geo.version_no ? eventHref(geo.id) : eventVersionHref(geo.id, number),
    historyHref: eventHistoryHref(geo.id),
  };
}

/** `POST /events`; returns the new id. */
export function createEvent(
  input: EventWriteInput & { geolocator_invites?: string[] }
): Promise<{ id: string }> {
  return apiFetch<{ id: string }>("/events", {
    method: "POST",
    body: JSON.stringify({
      ...eventWriteBody(input),
      ...geolocatorInvites(input.geolocator_invites),
    }),
  });
}

/** Open a request: `POST /events/requests`. The coordinate guess is optional and the floor is a
 *  direct or indirect source with a file. */
export function createEventRequest(input: EventWriteInput): Promise<EventDetail> {
  return apiFetch<EventDetail>("/events/requests", {
    method: "POST",
    body: JSON.stringify(eventWriteBody(input)),
  });
}

/** Correct an open request: `PUT /events/{id}/request`, owner-only, `requested`-only. No
 *  version is filed (a request is a question, not a vouched claim): the row is overwritten.
 *  Posting no guess clears it. */
export function updateEventRequest(id: string, input: EventWriteInput): Promise<EventDetail> {
  return apiFetch<EventDetail>(`/events/${id}/request`, {
    method: "PUT",
    body: JSON.stringify(eventWriteBody(input)),
  });
}

/** `POST /events/import-from-tweet`: runs detection over one of your own X posts and
 *  returns the detections created, updated or left alone, plus warnings. */
export function importFromPost(url: string): Promise<TweetImportOutcome> {
  return apiFetch<TweetImportOutcome>("/events/import-from-tweet", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

/** Step 1: `POST /events/import-archive/presign` mints the staging key and a presigned upload target. */
export function presignArchiveUpload(): Promise<ArchiveImportPresign> {
  return apiFetch<ArchiveImportPresign>("/events/import-archive/presign", {
    method: "POST",
  });
}

/** The upload leg failed in transit; nothing is staged, so a retry is safe. Distinct from
 *  `archive_too_large`, which is terminal. */
export class ArchiveUploadError extends Error {
  constructor() {
    super("The upload didn't complete. Check your connection and try again.");
    this.name = "ArchiveUploadError";
  }
}

/** Whether a 413 came from the dev upload endpoint rather than an intermediary. */
function isDevUploadTooLarge(body: string): boolean {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return false;
  }
  return readResponse(413, parsed, null).code === "upload_too_large";
}

/** Classify a non-2xx from the storage POST. An over-cap body is terminal (S3: 400
 *  `EntityTooLarge`; dev endpoint: 413). The 413 is matched on that endpoint's body, since
 *  a proxy can 413 an under-cap body and a retry would work. Everything else is transit. */
function uploadFailure(status: number, body: string): Error {
  const tooLarge =
    body.includes("<Code>EntityTooLarge</Code>") ||
    (status === 413 && isDevUploadTooLarge(body));
  return tooLarge ? archiveTooLarge() : new ArchiveUploadError();
}

/** Step 2: POST the stripped zip straight to storage. XHR for progress events; `fields`
 *  precede the file part (S3 ignores later ones); no credentials (the presigned policy
 *  authorizes). `onProgress` gets raw byte counts. */
export function uploadArchive(
  upload: ArchiveImportPresign["upload"],
  file: File,
  onProgress?: (loadedBytes: number, totalBytes: number) => void
): Promise<void> {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    for (const [name, value] of Object.entries(upload.fields)) {
      fd.append(name, value);
    }
    fd.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", upload.url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(uploadFailure(xhr.status, xhr.responseText ?? ""));
    xhr.onerror = () => reject(new ArchiveUploadError());
    xhr.send(fd);
  });
}

/** Step 3: `POST /events/import-archive` verifies the staged object and enqueues the
 *  backfill (202, `queued`). The worker lands rows as `detected` and emails the outcome.
 *  `postEstimate` is the strip's cosmetic volume hint. */
export function enqueueArchiveImport(
  uploadKey: string,
  postEstimate: number
): Promise<ArchiveImportJob> {
  return apiFetch<ArchiveImportJob>("/events/import-archive", {
    method: "POST",
    body: JSON.stringify({ upload_key: uploadKey, estimated_post_count: postEstimate }),
  });
}

function getImportJob(jobId: string): Promise<ArchiveImportJob> {
  return apiFetch<ArchiveImportJob>(`/events/import-archive/${jobId}`);
}

/** The poll gave up while the job may still land: lost sight, not failure. The completion
 *  email is the durable signal. */
export class ImportPollLost extends Error {}

const IMPORT_POLL_INTERVAL_MS = 2500;
const IMPORT_POLL_MAX_ERRORS = 8;
const IMPORT_POLL_TIMEOUT_MS = 15 * 60_000;

/** Poll until the job is `done` or `failed`. Transient errors retry; `IMPORT_POLL_MAX_ERRORS`
 *  consecutive misses or `IMPORT_POLL_TIMEOUT_MS` throw `ImportPollLost`. `onUpdate` fires on
 *  every successful poll, for live progress. */
export async function awaitImportJob(
  jobId: string,
  onUpdate?: (job: ArchiveImportJob) => void,
): Promise<ArchiveImportJob> {
  const deadline = Date.now() + IMPORT_POLL_TIMEOUT_MS;
  let consecutiveErrors = 0;
  for (;;) {
    try {
      const job = await getImportJob(jobId);
      consecutiveErrors = 0;
      onUpdate?.(job);
      if (job.status === "done" || job.status === "failed") return job;
    } catch {
      consecutiveErrors += 1;
      if (consecutiveErrors >= IMPORT_POLL_MAX_ERRORS) {
        throw new ImportPollLost("import job polling lost after repeated errors");
      }
    }
    if (Date.now() >= deadline) {
      throw new ImportPollLost("import job polling timed out");
    }
    await new Promise((resolve) => setTimeout(resolve, IMPORT_POLL_INTERVAL_MS));
  }
}

/** Human labels of what stops a detection from publishing; empty means "ready" (only the
 *  conflict and source kind choices remain).
 *  Mirrors the publish floor a detection's stored row must clear on the server, and only that:
 *  form-level requirements (title) are excluded. The server stays the authority.
 *  `services/events.detection_ready_predicate` is the SQL behind the queue's `readiness`
 *  filter; both are held to `backend/tests/events/_readiness_cases.py` and its mirror in
 *  `events.test.ts`. */
export function batchCompletionBlockers(geo: {
  coords: unknown | null;
  proof: string | null;
  sources: readonly Pick<Source, "role" | "links" | "media">[];
}): string[] {
  // In the server's check order.
  const missing: string[] = [];
  if (!geo.coords) missing.push(FIELD_LABELS.coordinates);
  // The leg the queue most often has to flag.
  if (!geo.proof || !proofHasImage(geo.proof)) missing.push(FIELD_LABELS.proof_image);
  if (geo.sources.some((s) => s.links.length === 0 && s.media === null)) {
    missing.push(FIELD_LABELS.source_link);
  }
  if (!geo.sources.some((s) => isEvidenceRole(s.role) && s.media !== null)) {
    missing.push(FIELD_LABELS.source_file);
  }
  return missing;
}

/** The label of the provenance link (`detected_from_url`). The bot writes that link on requests as
 *  well as detections; `requested_by` survives fulfilment, so a bot-opened request keeps its label
 *  once someone geolocates it. */
export function provenanceLabel(openedAsRequest: boolean): string {
  return openedAsRequest ? "Requested from" : EVENT_FIELDS.detected_from.label;
}

/** `POST /events/{id}/close`: withdraw a request, reject a detection, or retract a
 *  geolocation (owner-only). The reason is public, so required; closing is terminal. */
export function closeEvent(id: string, closeReason: string): Promise<EventDetail> {
  return apiFetch<EventDetail>(`/events/${id}/close`, {
    method: "POST",
    body: JSON.stringify({ close_reason: closeReason }),
  });
}

/** What a form's source editors hold against the floor (`sourceFloor`). */
export interface SourceFloorState {
  /** A direct or indirect source carries a file. */
  hasEvidenceFile: boolean;
  /** Some source has neither a URL nor a file. */
  missingLink: boolean;
}

/** Raw input values a geolocation form validates before submit. */
export interface EventFieldsState {
  title: string;
  lat: string;
  lng: string;
  proof: string | null;
  sources: SourceFloorState;
  hasConflict: boolean;
  /** A linked site still waits for the effect the event shows there. */
  siteEffectMissing?: boolean;
}

/** Every unmet required field for a geolocation, all at once: `label` for
 *  `IncompleteFormAnnouncer`, `key` for the highlight. Mirrors the backend evidence floor
 *  (`docs/api.md#evidence-floor`). Proof must carry an image (`proofHasImage`): text alone
 *  can't be audited. */
export function missingEventFields(s: EventFieldsState): MissingField[] {
  // Strict parse: `"48.85abc"` is missing, not truncated to 48.85.
  const coordsValid = coordinatePair(s.lat, s.lng) !== null;

  // The request floor, then the rest in page order.
  const missing = missingEventRequestFields(s);
  const add = (key: MissingFieldKey) => missing.push({ key, label: FIELD_LABELS[key] });
  // "Proof" (none) and "Proof image" (text-only) are distinct misses.
  if (!s.proof) add("proof");
  else if (!proofHasImage(s.proof)) add("proof_image");
  if (!coordsValid) add("coordinates");
  if (!s.hasConflict) add("conflict_tag");
  if (s.siteEffectMissing) add("site_effect");
  return missing;
}

/** The unmet fields as a submit button's count badge names them: `2 missing: Title, Conflict`. */
export function missingSummary(missing: readonly { label: string }[]): string {
  return `${missing.length} missing: ${missing.map((m) => m.label).join(", ")}`;
}

/** Every unmet required field for a request: a title, a direct or indirect source with a
 *  file, and every source with a URL or a file. Mirrors `POST /events/requests`. */
export function missingEventRequestFields(s: {
  title: string;
  sources: SourceFloorState;
}): MissingField[] {
  const missing: MissingField[] = [];
  const add = (key: MissingFieldKey) => missing.push({ key, label: FIELD_LABELS[key] });
  if (!s.title.trim()) add("title");
  if (!s.sources.hasEvidenceFile) add("source_file");
  if (s.sources.missingLink) add("source_link");
  return missing;
}
