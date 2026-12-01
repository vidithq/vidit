import type { components, operations } from "@/lib/api-types";
import { appendEventFilterParams, type EventFilterParams } from "./search";
import type { EventDetail, EventOrigin, EventStatus } from "@/types";
import type { FieldName } from "./fieldHelp";

export const EVENT_ORIGIN_LABELS: Record<EventOrigin, string> = {
  manual: "Manual",
  x_bot: "X bot",
  x_archive: "X archive",
  azimut: "Azimut",
  osa: "OSA file",
};

/** A required field a create/edit form is still missing; `key` drives the in-form highlight. */
export type MissingFieldKey =
  | "title"
  | "coordinates"
  | "source_file"
  | "source_role"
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
  origin: { label: "Origin", concept: "origin" },
  occurred_date: { label: "Event date", concept: "occurred_date" },
  occurred_time: { label: "Event time", concept: "occurred_time" },
  created_at: { label: "Added", concept: "added" },
  conflicts: { label: "Conflict", concept: "conflict" },
  tags: { label: "Tags" },
  requested_by: { label: "Requested by", concept: "requested_by" },
} as const satisfies Record<string, FieldName>;

/** One label per field key, read by the validators. */
export const FIELD_LABELS: Record<MissingFieldKey, string> = {
  title: EVENT_FIELDS.title.label,
  coordinates: EVENT_FIELDS.coordinates.label,
  source_file: "Source file",
  source_role: "Source role",
  source_link: "Source URL",
  proof: "Proof",
  proof_image: "Proof image",
  conflict_tag: EVENT_FIELDS.conflicts.label,
  site_effect: "Effect at a linked site",
};

/** The unmet fields as a submit button's count badge names them: `2 missing: Title, Conflict`. */
export function missingSummary(missing: readonly { label: string }[]): string {
  return `${missing.length} missing: ${missing.map((m) => m.label).join(", ")}`;
}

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

/** Word and emphasis per event lifecycle status, shared by `<StatusBadge>`, version history
 *  rows, filter labels, and the event share card. */
export const EVENT_STATUS_META: Record<
  EventStatus,
  { label: string; tone: "accent" | "neutral" }
> = {
  requested: { label: "Requested", tone: "accent" },
  detected: { label: "Draft", tone: "accent" },
  geolocated: { label: "Geolocated", tone: "neutral" },
  closed: { label: "Closed", tone: "neutral" },
};

/** What version 0 was: its name (the selector, the history, the banner), the status it reads
 *  with, the verb of its banner, and the field of the row that opened it, whom it credits. */
export const VERSION_ZERO_META: Record<
  NonNullable<EventDetail["version_zero"]>,
  { label: string; status: EventStatus; verb: string; credit: "requested_by" | "owner" }
> = {
  request: { label: "Request", status: "requested", verb: "asked", credit: "requested_by" },
  detection: { label: "Draft", status: "detected", verb: "imported", credit: "owner" },
};

/** The label of the origin provenance row. The bot writes a link on requests as well as
 *  drafts; `requested_by` survives fulfilment, so a bot-opened request keeps its label once
 *  someone geolocates it. */
export function provenanceLabel(openedAsRequest: boolean): string {
  return openedAsRequest ? "Requested from" : EVENT_FIELDS.origin.label;
}
