import { ACTION_ICONS } from "@/components/ui/Button";

import { apiFetch, apiFetchPage } from "./api";
import type { components } from "./api-types";
import { EVENT_TITLE_MAX_LEN, eventListPath } from "./events";
import { countLabel, formatDate } from "./format";
import { eventFilterFields, hitsOf, search, type EventFilterParams } from "./search";
import type { Source } from "./sources";
import type {
  EventDetail,
  EventListItem,
  EventStatus,
  MapPoint,
  SearchEventHit,
} from "@/types";
import { withCursor } from "./pagination";
import { userPath } from "./users";
import { BULK_ADD_MAX_EVENTS, CASE_DESCRIPTION_MAX_LEN } from "./api-constants";

/** The cases surface: routes, the caps, and the meta line and item pins
 *  every case surface prints. */

/** The event title cap, which `schemas/case` applies to create and update alike. */
export const CASE_TITLE_MAX_LEN = EVENT_TITLE_MAX_LEN;

/** `CASE_DESCRIPTION_MAX_LEN` counts the plain-text projection of the description HTML
 *  (`lib/proof.tsx::htmlText`), as `services/cases` does, so bolding a word costs no
 *  characters. */
export { BULK_ADD_MAX_EVENTS, CASE_DESCRIPTION_MAX_LEN };

export type Case = components["schemas"]["CaseRead"];
export type CaseDetail = components["schemas"]["CaseDetail"];

/** Sanitized HTML like an event's proof body, minus images. A read carries it beside
 *  `description_text`, its plain-text projection. */
export type CaseDescription = Case["description"];

/** One mosaic tile: an item's media url, its file kind (picks the rendering element) and
 *  its role (a proof image has no display derivatives, see `lib/mediaUrls.ts`). */
export type CaseCoverTile =
  components["schemas"]["CaseCoverTile"];

export type CaseMembership =
  components["schemas"]["CaseMembershipRead"];

/** The mark that names a case wherever a surface says what kind of thing it is.
 *  The profile card wears none: its mosaic tells cases apart. */
export const CaseIcon = ACTION_ICONS.collect;

export function caseHref(id: string): string {
  return `/cases/${encodeURIComponent(id)}`;
}

export function caseEditHref(id: string): string {
  return `${caseHref(id)}/edit`;
}

export const NEW_CASE_EVENT_PARAM = "event";

/** The create page. `eventId` puts that event on the new case and returns to the
 *  event afterwards. */
export function newCaseHref(eventId?: string): string {
  return eventId
    ? `/cases/new?${NEW_CASE_EVENT_PARAM}=${encodeURIComponent(eventId)}`
    : "/cases/new";
}

/** The first page of an analyst's cases, newest first, `limit` rows long. */
export function userCasesPath(username: string, limit: number): string {
  return `${userPath(username)}/cases?limit=${limit}`;
}

export function eventCasesPath(eventId: string): string {
  return `/events/${encodeURIComponent(eventId)}/cases`;
}

/** One page of a case's items, oldest event first; `cursor` is null for the first. */
export function caseEventsPath(
  id: string,
  cursor: string | null,
): string {
  return withCursor(`/cases/${encodeURIComponent(id)}/events`, cursor);
}

/** The case's page opened on a 1-based `?step=`. */
export function caseStepHref(id: string, step: number): string {
  return `${caseHref(id)}?step=${step}`;
}

/** Ceiling on a runaway read, not a page size. Past it the page holds the earliest 500
 *  items by event date, and nothing on the page marks the cut. */
export const READER_MAX_ITEMS = 500;

/** Every page of a case's items in one read, following the `Link: rel="next"`
 *  cursor: the page needs the whole sequence for `N of M`, and one read keeps the pins,
 *  the panel and the list describing the same case. Bounded by `READER_MAX_ITEMS`. */
export async function fetchCaseSequence(
  id: string,
  signal?: AbortSignal,
): Promise<EventListItem[]> {
  const items: EventListItem[] = [];
  let cursor: string | null = null;
  for (;;) {
    // Annotated: TypeScript cannot resolve `cursor` from the call alone.
    const page: { items: EventListItem[]; nextCursor: string | null } =
      await apiFetchPage<EventListItem[]>(caseEventsPath(id, cursor), {
        signal,
      });
    items.push(...page.items);
    if (items.length >= READER_MAX_ITEMS) return items.slice(0, READER_MAX_ITEMS);
    if (page.nextCursor === null) return items;
    cursor = page.nextCursor;
  }
}

/** Step a reader link opens on, read off `?step=`: 1-based, clamped into the sequence;
 *  anything but a positive whole number is step 1. */
export function readerStep(raw: string | null, total: number): number {
  if (total <= 0) return 1;
  if (!raw || !/^\d+$/.test(raw)) return 1;
  return Math.min(Math.max(Number.parseInt(raw, 10), 1), total);
}

/** Statuses a case may hold. Mirrors `services/event_filters.collectable_events`, the
 *  one predicate the list, count, date range, mosaic and add verb read; a status it drops
 *  would invite a tick the add verb refuses with a 409. */
export const COLLECTABLE_STATUSES: EventStatus[] = ["geolocated", "detected"];

/** One row of the event picker: the slots a compact `<Item>` fills. */
export type PickableEvent = Pick<
  EventListItem,
  | "id"
  | "title"
  | "status"
  | "media"
  | "is_graphic"
  | "occurred_date"
  | "coords"
  | "tags"
>;

/** Rows the picker's add block ever shows, whichever source answers: a way to reach one
 *  event, not a second catalogue. */
export const PICKER_ROW_LIMIT = 5;

/** The analyst's collectable events, newest first. The cursor-paged list endpoint serves
 *  this half so the block knows from the cursor whether more stand behind its rows. */
export function pickerBrowsePath(
  username: string,
  cursor: string | null,
): string {
  return eventListPath({
    view: "located",
    show: COLLECTABLE_STATUSES,
    author: username,
    limit: PICKER_ROW_LIMIT,
    cursor,
  });
}

/** An event's own read as a picker row. Uses the detail's `thumbnail` (source attachment,
 *  else first proof image) since `media` carries source attachments alone. */
export function pickableFromDetail(event: EventDetail): PickableEvent {
  return {
    id: event.id,
    title: event.title,
    status: event.status,
    media: event.thumbnail,
    is_graphic: event.is_graphic,
    occurred_date: event.occurred_date,
    coords: event.coords,
    tags: event.tags,
  };
}

/** A search hit as a picker row (the hit's thumbnail list of at most one is the `media`). */
export function pickableFromHit(hit: SearchEventHit): PickableEvent {
  return {
    id: hit.id,
    title: hit.title,
    status: hit.status,
    media: hit.media[0] ?? null,
    is_graphic: hit.is_graphic,
    occurred_date: hit.occurred_date,
    coords: hit.lat !== null && hit.lng !== null ? { lat: hit.lat, lng: hit.lng } : null,
    tags: hit.tags,
  };
}

/** The analyst's collectable events matching a query, via `/search` (the endpoint that
 *  reads words). `total` is the pre-cap match count. */
export async function searchPickableEvents(
  username: string,
  q: string,
): Promise<{ items: PickableEvent[]; total: number }> {
  const response = await search({
    q,
    types: ["event"],
    author: username,
    show: COLLECTABLE_STATUSES,
    limit: PICKER_ROW_LIMIT,
  });
  return {
    items: hitsOf(response.hits, "event").map(pickableFromHit),
    total: response.total,
  };
}

/** Open a case with a required title and description. `eventIds` rides the create so
 *  one refusal rolls back the whole transaction, never a partly filled case. */
export function createCase(
  title: string,
  description: CaseDescription,
  eventIds: string[] = [],
): Promise<Case> {
  return apiFetch<Case>("/cases", {
    method: "POST",
    body: JSON.stringify({ title, description, event_ids: eventIds }),
  });
}

/** Both fields ride every edit, so a renamed case cannot keep describing the old one. */
export function updateCase(
  id: string,
  title: string,
  description: CaseDescription,
): Promise<Case> {
  return apiFetch<Case>(`/cases/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({ title, description }),
  });
}

/** Attach an existing source or create a new collected source on a case (`POST /cases/{id}/sources`). */
export function addCaseSource(
  caseId: string,
  body: components["schemas"]["CaseSourceAdd"],
): Promise<Source> {
  return apiFetch<Source>(`/cases/${encodeURIComponent(caseId)}/sources`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Detach a collected source from a case (`DELETE /cases/{id}/sources/{source_id}`). */
export function removeCaseSource(caseId: string, sourceId: string): Promise<void> {
  return apiFetch<void>(
    `/cases/${encodeURIComponent(caseId)}/sources/${encodeURIComponent(sourceId)}`,
    { method: "DELETE" },
  );
}

export function deleteCase(id: string): Promise<void> {
  return apiFetch<void>(`/cases/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

/** Idempotent server-side, so the panel can re-send an uncertain row. */
export function addEventToCase(
  caseId: string,
  eventId: string,
): Promise<void> {
  return apiFetch<void>(
    `/cases/${encodeURIComponent(caseId)}/events/${encodeURIComponent(eventId)}`,
    { method: "PUT" },
  );
}

export type BulkAddResult = components["schemas"]["CaseBulkAddResult"];

/** One search as the server resolves it: the query and the search page's filters. */
export type SearchMatchParams = { q: string } & EventFilterParams;

/** What a bulk add shelves: explicit event ids, or every collectable event a search matches
 *  less `excludeEventIds`. */
export type BulkTarget =
  | { eventIds: string[] }
  | { match: SearchMatchParams; excludeEventIds?: string[] };

/** A selection handed from the search page to `/cases/new`: what to add, how many
 *  geolocations that is, the page to return to on Cancel, and, for checked rows, the rows
 *  themselves (loaded search hits as picker rows), so the create page reads no event. A match
 *  carries none. About a kilobyte a row, so the 500-event cap keeps an entry well under the few
 *  megabytes `sessionStorage` holds. */
export interface SelectionHandoff {
  target: BulkTarget;
  count: number;
  from: string;
  rows: PickableEvent[];
}

export const NEW_CASE_SELECTION_PARAM = "selection";

const HANDOFF_PREFIX = "vidit:case-selection:";

/** A handoff older than this reads as missing: the create page opens an empty form. */
const HANDOFF_TTL_MS = 30 * 60 * 1000;

/** Park a selection in `sessionStorage` under a fresh token and return the create page's URL
 *  carrying the token, so no id list rides the URL. Storage that throws (a private window,
 *  blocked site data) yields the plain create page. */
export function newCaseFromSelectionHref(handoff: SelectionHandoff): string {
  const token = crypto.randomUUID();
  try {
    window.sessionStorage.setItem(
      HANDOFF_PREFIX + token,
      JSON.stringify({ ...handoff, at: Date.now() }),
    );
  } catch {
    return newCaseHref();
  }
  return `/cases/new?${NEW_CASE_SELECTION_PARAM}=${encodeURIComponent(token)}`;
}

/** The handoff a token names, or `null` when it is missing, malformed or past its TTL. */
export function readSelectionHandoff(token: string): SelectionHandoff | null {
  try {
    const raw = window.sessionStorage.getItem(HANDOFF_PREFIX + token);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SelectionHandoff & { at?: number };
    const target = parsed.target as Partial<{ eventIds: unknown; match: unknown }> | undefined;
    const shaped =
      !!target &&
      (Array.isArray(target.eventIds) || (typeof target.match === "object" && target.match !== null));
    if (!shaped || typeof parsed.count !== "number" || typeof parsed.at !== "number") return null;
    if (!Array.isArray(parsed.rows)) return null;
    const rows = parsed.rows.filter(
      (row): row is PickableEvent =>
        typeof row === "object" && row !== null && typeof row.id === "string" && typeof row.title === "string",
    );
    if (Date.now() - parsed.at > HANDOFF_TTL_MS) return null;
    // An in-app path only, so a planted entry cannot send Cancel off the site.
    const from =
      typeof parsed.from === "string" && /^\/(?!\/)/.test(parsed.from) ? parsed.from : "/search";
    return { target: parsed.target, count: parsed.count, from, rows };
  } catch {
    return null;
  }
}

/** Drop a handoff once its case exists, so Back to the create page cannot add it twice. */
export function clearSelectionHandoff(token: string): void {
  try {
    window.sessionStorage.removeItem(HANDOFF_PREFIX + token);
  } catch {
    // Nothing to clear when storage is unavailable.
  }
}

function searchMatchBody({ q, ...filters }: SearchMatchParams) {
  return { q, filters: eventFilterFields(filters) };
}

/** Rows a page of a match's events holds on the create page, one **Show more** at a time. */
const MATCH_PAGE_SIZE = 20;

/** One page of the caller's collectable events a match names, newest first:
 *  `POST /cases/collectable-events`, the set the bulk add shelves. Pair with
 *  `collectableEventsBody` as `useCursorList`'s body. */
export function collectableEventsPath(cursor: string | null): string {
  const params = new URLSearchParams({ limit: String(MATCH_PAGE_SIZE) });
  if (cursor) params.set("cursor", cursor);
  return `/cases/collectable-events?${params}`;
}

export function collectableEventsBody(match: SearchMatchParams): string {
  return JSON.stringify(searchMatchBody(match));
}

/** `POST /cases/{id}/events`: many events in one write, by id or by the search that
 *  lists them. Idempotent; at most 500 events, else a 422 `too_many_events`. */
export function addEventsToCase(
  caseId: string,
  target: BulkTarget,
): Promise<BulkAddResult> {
  const body =
    "eventIds" in target
      ? { event_ids: target.eventIds }
      : {
          match: searchMatchBody(target.match),
          exclude_event_ids: target.excludeEventIds ?? [],
        };
  return apiFetch<BulkAddResult>(
    `/cases/${encodeURIComponent(caseId)}/events`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

/** How many of the caller's events `match` lists in the Geolocations group that a case
 *  can hold: the set `addEventsToCase` shelves for the same match. */
export async function countCollectableMatches(
  match: SearchMatchParams,
  signal?: AbortSignal,
): Promise<number> {
  const res = await apiFetch<components["schemas"]["CollectableCount"]>(
    "/cases/collectable-count",
    { method: "POST", body: JSON.stringify(searchMatchBody(match)), signal },
  );
  return res.total;
}

/** Idempotent; never re-checks the event's state, so a membership whose event has since
 *  closed still clears. */
export function removeEventFromCase(
  caseId: string,
  eventId: string,
): Promise<void> {
  return apiFetch<void>(
    `/cases/${encodeURIComponent(caseId)}/events/${encodeURIComponent(eventId)}`,
    { method: "DELETE" },
  );
}

/** One phrasing for the page meta line, the profile card and the panel row. */
export function eventCountLabel(count: number): string {
  return countLabel(count, "event");
}

/** The meta line the profile card and the share texts print: the count (zero included), then
 *  the span of item dates when they carry any. */
export function caseMetaSegments(caseRecord: Case): string[] {
  const span = caseSpanLabel(caseRecord.first_date, caseRecord.last_date);
  return [eventCountLabel(caseRecord.event_count), ...(span ? [span] : [])];
}

/** The span the item dates cover, null without a date; one day prints once, not as a range. */
export function caseSpanLabel(first: string | null, last: string | null): string | null {
  if (!first || !last) return null;
  return first === last ? formatDate(first) : `${formatDate(first)} to ${formatDate(last)}`;
}

/** The items as map points for `<Map>`. Read off the already loaded rows (there is no
 *  points endpoint per case, and a second read could frame a different set). No
 *  coordinates, no pin. The two date slots are the map page's scrubber payload, unused by
 *  an embedded map. */
export function casePoints(
  items: Pick<EventListItem, "id" | "coords" | "occurred_date" | "status">[],
): MapPoint[] {
  return items.flatMap((item) =>
    item.coords
      ? [
          [
            item.id,
            item.coords.lat,
            item.coords.lng,
            item.occurred_date,
            item.occurred_date ?? "",
            item.status === "detected" ? 1 : 0,
          ] as MapPoint,
        ]
      : [],
  );
}

/** Merge manual picks with loaded matched search rows, deduplicating overlapping ids.
 *  A pick that also appears in `matched.rows` counts once in both `events` and `count`. */
export function dedupeHeldEvents(
  events: readonly PickableEvent[],
  matched?: { rows: readonly PickableEvent[]; total: number },
): { events: PickableEvent[]; count: number } {
  const seen = new Set(events.map((e) => e.id));
  if (!matched) return { events: [...events], count: events.length };
  const extra: PickableEvent[] = [];
  let overlap = 0;
  for (const row of matched.rows) {
    if (seen.has(row.id)) {
      overlap += 1;
    } else {
      seen.add(row.id);
      extra.push(row);
    }
  }
  return {
    events: [...events, ...extra],
    count: events.length + Math.max(0, matched.total - overlap),
  };
}
