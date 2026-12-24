import { ApiError, apiFetch, errorMessage } from "./api";
import type { components } from "./api-types";
import { clipsEqual, type ClipRange } from "./clips";
import { coordinatePair, LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN } from "./coordinates";
import type { ErrorCode } from "./errors";
import { countLabel, DAY_MS, safeHostname, toDatetimeLocalUTC, toDateUTC, toTimeUTC } from "./format";
import type { FieldName } from "./fieldHelp";
import { sourceHistoryHref, sourceHref } from "./routes";
import { userPath } from "./users";
import type { VersionedRecord, VersionEntry } from "./versions";
import type { ArchivedLink, Media } from "@/types";
import {
  EVIDENCE_ROLES,
  FACEBOOK_RESERVED_OWNERS,
  IMPORTABLE_LINK_PATTERNS,
  MAX_LINKS_PER_SOURCE,
  MAX_SOURCES_PER_EVENT,
  SOURCE_TITLE_MAX_LEN,
  SOURCE_URL_MAX_LEN,
} from "./api-constants";

/** One source of an event, in the event's source order. */
export type Source = components["schemas"]["SourceRead"];
type SourceLink = components["schemas"]["SourceLinkRead"];
type PostedAtPrecision = SourceLink["posted_at_precision"];
/** A staged file (`POST /uploads`), referenced by a source's `upload_id` or a proof body's
 *  `storage_url`. */
export type Upload = components["schemas"]["UploadRead"];
type LinkUpload = components["schemas"]["LinkUploadRead"];
export type SourceRole = NonNullable<Source["role"]>;
export type { ClipRange };
export type CaptureDevice = NonNullable<Source["capture_device"]>;
/** `POST /sources/check`: the provider each link opens. */
export type SourceCheck = components["schemas"]["SourceCheckRead"];
export type ImageryProvider = components["schemas"]["ImageryProviderRead"];
type ImageryDevice = components["schemas"]["SourceCheck"]["capture_device"];

/** Each source field's name and `?`, for the source block's rows and the editor's labels. The
 *  key order is the order both read in; the block has no file row and no graphic row. */
export const SOURCE_FIELDS = {
  file: { label: "File", concept: "source_file" },
  title: { label: "Title" },
  role: { label: "Role", concept: "source_role" },
  clips: { label: "Clips", concept: "source_clips" },
  capture_device: { label: "Capture device", concept: "capture_device" },
  links: { label: "Links", concept: "source_links" },
  posted: { label: "Posted" },
  captured_at: { label: "Captured", concept: "captured_at" },
  capture_position: { label: "Capture position", concept: "capture_position" },
  tags: { label: "Tags" },
  is_graphic: { label: "Graphic content", concept: "graphic_content" },
} as const satisfies Record<string, FieldName>;

/** A source's name by its position in the event ("Source 2"). */
export const sourceName = (index: number): string => `Source ${index + 1}`;

/** Keyed by the generated union, so a role the backend adds fails the type-check. */
export const ROLE_LABELS: Record<SourceRole, string> = {
  direct: "Direct",
  indirect: "Indirect",
  context: "Context",
};

/** In the order the API serves sources. */
export const SOURCE_ROLES = Object.keys(ROLE_LABELS) as SourceRole[];

/** Whether a source of this role supports a publication: the evidence floor counts it. */
export const isEvidenceRole = (role: SourceRole | null): boolean =>
  role !== null && (EVIDENCE_ROLES as readonly string[]).includes(role);

export { MAX_LINKS_PER_SOURCE, MAX_SOURCES_PER_EVENT, SOURCE_TITLE_MAX_LEN, SOURCE_URL_MAX_LEN };

/** Keyed by the generated union, so a capture device the backend adds fails the type-check. */
export const CAPTURE_DEVICE_LABELS: Record<CaptureDevice, string> = {
  smartphone: "Smartphone",
  camera: "Camera",
  static_camera: "Static camera",
  drone: "Drone",
  aircraft: "Aircraft",
  satellite: "Satellite",
  dashcam: "Dashcam",
  body_cam: "Body / helmet cam",
};

export const CAPTURE_DEVICES = Object.keys(CAPTURE_DEVICE_LABELS) as CaptureDevice[];

export const CAPTURE_DEVICE_OPTIONS = CAPTURE_DEVICES.map((value) => ({
  value,
  label: CAPTURE_DEVICE_LABELS[value],
}));

/** Keyed by the generated union of the capture devices the provider check covers. */
const IMAGERY_DEVICES: Record<ImageryDevice, true> = { satellite: true, aircraft: true };

/** Whether the imagery provider check covers a source with this capture device. */
export const isImageryDevice = (device: CaptureDevice | null): device is ImageryDevice =>
  device !== null && device in IMAGERY_DEVICES;

/** The first URL of an event's sources, for the one-host labels of a row or card. */
export function firstSourceUrl(event: { sources: Pick<Source, "links">[] }): string | null {
  return event.sources.flatMap((s) => s.links)[0]?.url ?? null;
}

const FILE_KIND_LABELS: Record<Media["kind"], string> = { image: "photo", video: "video" };

/** A source's capture device as a reading surface prints it, with its file's kind when it has a
 *  file: `Drone · video`. When no capture device is set, prints the file's kind alone, or null
 *  without a file; a row named "Capture device" must not call it. */
export function captureDeviceLabel(source: {
  capture_device: CaptureDevice | null;
  media: Pick<Media, "kind"> | null;
}): string | null {
  const file = source.media ? FILE_KIND_LABELS[source.media.kind] : null;
  if (source.capture_device === null) return file ? file[0].toUpperCase() + file.slice(1) : null;
  const device = CAPTURE_DEVICE_LABELS[source.capture_device];
  return file ? `${device} · ${file}` : device;
}

/** One entry of an event write's `sources` JSON field. */
export type SourceCreate = Omit<
  Required<components["schemas"]["SourceCreate"]>,
  "publish_event_ids" | "replaces_draft_source_id"
> & {
  publish_event_ids?: string[];
  replaces_draft_source_id?: string | null;
};
type SourceCreateRequest = components["schemas"]["SourceCreateRequest"];
type SourceUpdateRequest = components["schemas"]["SourceUpdateRequest"];
export type SourceListItem = components["schemas"]["SourceListItem"];
type SourceListResponse = components["schemas"]["SourceListResponse"];
export type SourceDetail = components["schemas"]["SourceDetail"];
export type CitingEvent = SourceDetail["citing_events"][number];
export type SourceMatch = components["schemas"]["SourceMatchRead"];
type SourceProbeRequest = components["schemas"]["SourceProbeRequest"];
type SourceProbeResponse = components["schemas"]["SourceProbeRead"];

export function sourceDisplayTitle(source: Pick<Source, "title" | "links">): string {
  const title = source.title.trim();
  if (title) return title;
  const host = source.links[0]?.url ? safeHostname(source.links[0].url) : "";
  return host || "Source";
}

export function sourceCitationLabel(eventCount = 0, caseCount = 0): string {
  const events = eventCount || 0;
  const cases = caseCount || 0;
  if (events === 0 && cases === 0) return "Uncited";
  const parts: string[] = [];
  if (events > 0) parts.push(countLabel(events, "event"));
  if (cases > 0) parts.push(countLabel(cases, "case"));
  return parts.join(" · ");
}

/** `kinds` stays empty until the post answers. */
export interface LinkPost {
  url: string;
  index: number;
  kinds: LinkUpload["post_media"];
}

/** A source file in a form. `stored` names the source's own stored file and posts `media_id`;
 *  `staged` posts `upload_id`, with the post it came from when it was imported from a link, or
 *  the URL of the proof image it was copied from. `failed` names the picked file, the link's
 *  host or the proof image. */
export type SourceFile =
  | { state: "stored"; media: Media }
  | { state: "uploading"; file: File; token: number; frames?: number }
  | { state: "importing"; post: LinkPost; token: number }
  | { state: "copying"; proof: string; token: number }
  | { state: "staged"; upload: Upload; post?: LinkPost; proof?: string; split?: GifSplitOf }
  | { state: "failed"; name: string; error: string };

/** The GIF a staged file is the first frame of, and how many frames it split into. */
type GifSplitOf = { name: string; frames: number };

/** Whether a source file is still on its way to the server: the write waits for it. */
export const fileRunning = (
  file: SourceFile | null
): file is Extract<SourceFile, { token: number }> =>
  file?.state === "uploading" || file?.state === "importing" || file?.state === "copying";

/** One link row as the form holds it: input strings, plus the stored values an untouched input
 *  posts back at full precision. */
export interface LinkDraft {
  url: string;
  /** UTC date (`YYYY-MM-DD`). */
  postedDate: string;
  /** Optional UTC time of day (`HH:MM`). */
  postedTime: string;
  /** The archived copy posted back as `snapshot_url`: the stored one until replaced. */
  snapshotUrl: string;
  /** What the link held when the form loaded, or null for a new row. */
  stored: {
    url: string;
    postedAt: string | null;
    postedAtPrecision: PostedAtPrecision;
    archived: ArchivedLink | null;
  } | null;
}

/** One source editor's state. */
export interface SourceDraft {
  /** React key; stable across reorders. */
  key: string;
  /** A stored source of this event, updated in place; null creates one. */
  id: string | null;
  /** Existing visible source id to attach on write (`source_id`). */
  sourceId?: string | null;
  /** Owner-owned v0 draft source id on this event that this citation replaces on save. */
  replacesDraftSourceId?: string | null;
  /** The source this one is a duplicate of, made in this form (`duplicatedDraft`). */
  duplicatedFromSourceId?: string | null;
  /** The owner of the source this one is a duplicate of, shown as a header pill. */
  duplicatedFromUsername?: string | null;
  title: string;
  role: SourceRole | null;
  /** Optional time ranges inside a cited video or audio source for this event. */
  clips: ClipRange[] | null;
  /** Null when not a capture or unknown. */
  captureDevice: CaptureDevice | null;
  /** UTC date (`YYYY-MM-DD`). */
  capturedDate: string;
  /** Optional UTC time of day (`HH:MM`). */
  capturedTime: string;
  /** The stored instant, posted back when the input still holds its seed. */
  storedCapturedAt: string | null;
  captureLat: string;
  captureLng: string;
  isGraphic: boolean;
  /** The stored source is flagged: only an admin clears it. */
  graphicLocked: boolean;
  links: LinkDraft[];
  tagIds: string[];
  file: SourceFile | null;
  /** The stored or attached source as the server serves it, which the form shows read-only when
   *  the event cites an earlier version of it or another analyst owns it (`readOnlySource`). */
  stored?: Source | null;
  /** Stored snapshot of an owned editable source when attached via `sourceDraftFromExisting`. */
  attachedSnapshot?: Source | null;
}

let keyCounter = 0;
const nextKey = () => `source-${++keyCounter}`;

export const blankLink = (): LinkDraft => ({
  url: "",
  postedDate: "",
  postedTime: "",
  snapshotUrl: "",
  stored: null,
});

/** The editor a form starts with, and the one **Add a source** appends. */
export function newSourceDraft(): SourceDraft {
  return {
    key: nextKey(),
    id: null,
    title: "",
    role: "direct",
    clips: null,
    captureDevice: null,
    capturedDate: "",
    capturedTime: "",
    storedCapturedAt: null,
    captureLat: "",
    captureLng: "",
    isGraphic: false,
    graphicLocked: false,
    links: [blankLink()],
    tagIds: [],
    file: null,
  };
}

const RELOADED_UPLOAD = "The page reloaded before this file finished uploading. Pick it again.";
const EXPIRED_UPLOAD = "This file's upload expired. Pick it again.";

function isMidnightUTC(iso: string): boolean {
  const ms = Date.parse(iso);
  return !isNaN(ms) && ms % DAY_MS === 0;
}

/** Split an ISO instant into `capturedDate` and optional `capturedTime`; midnight UTC omits the time. */
export function seedCapturedDateTime(iso: string | null): {
  capturedDate: string;
  capturedTime: string;
} {
  if (iso === null || isNaN(Date.parse(iso))) return { capturedDate: "", capturedTime: "" };
  return {
    capturedDate: toDateUTC(iso),
    capturedTime: isMidnightUTC(iso) ? "" : toTimeUTC(iso),
  };
}

function splitLegacyDateTime(
  legacy: string | undefined,
  storedIso: string | null | undefined,
  dateOnlyWhenMidnight: boolean,
): { date: string; time: string } {
  if (!legacy) return { date: "", time: "" };
  if (
    dateOnlyWhenMidnight &&
    storedIso &&
    isMidnightUTC(storedIso) &&
    legacy === toDatetimeLocalUTC(storedIso)
  ) {
    return { date: toDateUTC(storedIso), time: "" };
  }
  return { date: legacy.slice(0, 10), time: legacy.slice(11, 16) };
}

/** An editor a reload restores from its stored draft: a fresh key, since the key counter starts
 *  over, and a file that cannot stand any more turned into a refusal the slot prints. A request
 *  the reload cut, or a staged upload past its expiry, needs a new pick. */
export function restoredSourceDraft(draft: SourceDraft, now: number): SourceDraft {
  const { file } = draft;
  let restored = file;
  if (fileRunning(file)) {
    const name =
      file.state === "uploading"
        ? file.file.name
        : file.state === "importing"
          ? safeHostname(file.post.url)
          : "Proof image";
    restored = { state: "failed", name, error: RELOADED_UPLOAD };
  } else if (file?.state === "staged" && Date.parse(file.upload.expires_at) <= now) {
    restored = { state: "failed", name: file.upload.original_filename ?? "File", error: EXPIRED_UPLOAD };
  } else if (file?.state === "staged") {
    restored = { ...file, split: undefined };
  }
  const { capturedAt: legacyCapturedAt, ...draftRest } = draft as SourceDraft & {
    capturedAt?: string;
  };
  const captured =
    draftRest.capturedDate !== undefined
      ? { capturedDate: draftRest.capturedDate, capturedTime: draftRest.capturedTime ?? "" }
      : (() => {
          const { date, time } = splitLegacyDateTime(
            legacyCapturedAt,
            draftRest.storedCapturedAt,
            true,
          );
          return { capturedDate: date, capturedTime: time };
        })();
  const links = (draftRest.links ?? []).map((rawLink): LinkDraft => {
    const { postedAt: legacyPostedAt, ...linkRest } = rawLink as LinkDraft & { postedAt?: string };
    if (linkRest.postedDate !== undefined) {
      return { ...linkRest, postedTime: linkRest.postedTime ?? "" };
    }
    const { date, time } = splitLegacyDateTime(
      legacyPostedAt,
      linkRest.stored?.postedAt,
      linkRest.stored?.postedAtPrecision === "day",
    );
    return { ...linkRest, postedDate: date, postedTime: time };
  });
  return {
    ...draftRest,
    ...captured,
    clips: draftRest.clips ?? null,
    links,
    key: nextKey(),
    file: restored,
  };
}

function linkDraftsOf(links: SourceLink[]): LinkDraft[] {
  return links.map((link) => ({
    url: link.url,
    postedDate: toDateUTC(link.posted_at),
    postedTime: link.posted_at_precision === "day" ? "" : toTimeUTC(link.posted_at),
    snapshotUrl: link.archived?.url ?? "",
    stored: {
      url: link.url,
      postedAt: link.posted_at,
      postedAtPrecision: link.posted_at_precision,
      archived: link.archived,
    },
  }));
}

function draftFields(source: Source) {
  return {
    title: source.title,
    role: source.role,
    clips: source.clips ?? null,
    captureDevice: source.capture_device,
    ...seedCapturedDateTime(source.captured_at),
    storedCapturedAt: source.captured_at,
    captureLat: source.capture_position ? String(source.capture_position.lat) : "",
    captureLng: source.capture_position ? String(source.capture_position.lng) : "",
    tagIds: source.tags.map((t) => t.id),
  };
}

/** An editor seeded from a stored source of the event the form writes. */
export function sourceDraftFrom(source: Source): SourceDraft {
  return {
    key: nextKey(),
    id: source.id,
    ...draftFields(source),
    isGraphic: source.is_graphic,
    graphicLocked: source.is_graphic,
    links: source.links.length > 0 ? linkDraftsOf(source.links) : [blankLink()],
    file: source.media ? { state: "stored", media: source.media } : null,
    stored: source,
  };
}

/** Whether another analyst than the signed-in one owns `source`: only its owner edits it.
 *  Mirrors backend `events/sources.py::_action_for`; change both. */
export function isForeignSource(
  source: Pick<Source, "owner">,
  currentUsername: string | null,
): boolean {
  return currentUsername !== null && source.owner?.username !== currentUsername;
}

/** The source a draft shows read-only, or null for an editor: the event cites an earlier version
 *  of it, or another analyst owns it. */
export function readOnlySource(draft: SourceDraft, currentUsername: string | null): Source | null {
  const source = draft.stored;
  if (!source) return null;
  return source.head_id || isForeignSource(source, currentUsername) ? source : null;
}

/** A read-only draft swapped for the analyst's duplicate of its source, in the same place with
 *  the same role, which the analyst edits. */
export function duplicatedDraft(draft: SourceDraft, duplicate: SourceDetail): SourceDraft {
  return {
    ...sourceDraftFromExisting(duplicate, draft.role),
    clips: draft.clips,
    key: draft.key,
    duplicatedFromSourceId: duplicate.duplicated_from_source_id,
    duplicatedFromUsername: draft.stored?.owner?.username ?? null,
    ...(draft.replacesDraftSourceId ? { replacesDraftSourceId: draft.replacesDraftSourceId } : {}),
  };
}

/** A pinned editor swapped for the current version of its source, which the write attaches in
 *  the same place with the same role. */
export function currentVersionDraft(
  draft: SourceDraft,
  current: SourceDetail,
  currentUsername?: string | null,
): SourceDraft {
  return {
    ...sourceDraftFromExisting(current, draft.role, currentUsername),
    clips: draft.clips,
    key: draft.key,
    ...(draft.replacesDraftSourceId ? { replacesDraftSourceId: draft.replacesDraftSourceId } : {}),
  };
}

/** An editable draft swapped for a matched public source, keeping its key and role. When replacing
 *  an owner-owned v0 draft source on an event, records its id so saving removes the unused v0 row. */
export function citedMatchDraft(
  draft: SourceDraft,
  detail: SourceDetail,
  currentUsername?: string | null,
): SourceDraft {
  const replacedDraftId =
    draft.replacesDraftSourceId ??
    (draft.id &&
    draft.stored?.is_draft &&
    draft.stored.head_id === null &&
    !isForeignSource(draft.stored, currentUsername ?? null)
      ? draft.id
      : null);
  return {
    ...sourceDraftFromExisting(detail, draft.role, currentUsername),
    clips: draft.clips,
    key: draft.key,
    ...(replacedDraftId ? { replacesDraftSourceId: replacedDraftId } : {}),
  };
}

/** An editor seeded from an existing visible source the event form attaches, which cites it:
 *  read-only when another analyst owns it (`readOnlySource`). */
export function sourceDraftFromExisting(
  source: SourceListItem,
  role: SourceRole | null,
  currentUsername?: string | null,
): SourceDraft {
  const stored: Source = { ...source, role, clips: null };
  const readOnly =
    Boolean(source.head_id) ||
    (currentUsername !== undefined && isForeignSource(stored, currentUsername));
  return {
    key: nextKey(),
    id: null,
    sourceId: source.id,
    title: source.title,
    role,
    clips: null,
    captureDevice: source.capture_device,
    ...seedCapturedDateTime(source.captured_at),
    storedCapturedAt: source.captured_at,
    captureLat: source.capture_position ? String(source.capture_position.lat) : "",
    captureLng: source.capture_position ? String(source.capture_position.lng) : "",
    isGraphic: source.is_graphic,
    graphicLocked: source.is_graphic,
    links: source.links.length > 0 ? linkDraftsOf(source.links) : [blankLink()],
    tagIds: source.tags.map((t) => t.id),
    file: source.media ? { state: "stored", media: source.media } : null,
    stored,
    ...(readOnly ? {} : { attachedSnapshot: stored }),
  };
}

/** An editor seeded from a standalone source for `/sources/[id]/edit`. */
export function sourceDraftFromDetail(source: SourceDetail): SourceDraft {
  return {
    ...sourceDraftFrom(source),
    role: null,
    clips: null,
  };
}

/** The draft's file as the write names it, or null for none (an upload still running or a
 *  failed one names none). */
function fileReference(file: SourceFile | null): Pick<SourceCreate, "upload_id" | "media_id"> {
  return {
    media_id: file?.state === "stored" ? file.media.id : null,
    upload_id: file?.state === "staged" ? file.upload.id : null,
  };
}

/** A file that is, or is becoming, the source's: a running upload counts, so the publish counts do
 *  not flicker while it runs. `uploadsRunning` holds the write until it lands. */
export const holdsFile = (draft: SourceDraft): boolean =>
  draft.file !== null && draft.file.state !== "failed";

export interface SourceFloorState {
  /** A direct or indirect source carries a file. */
  hasEvidenceFile: boolean;
  /** No source is direct or indirect, yet a source holds a file: the gap is the role. */
  roleMissing: boolean;
  /** Some source has neither a URL nor a file. */
  missingLink: boolean;
}

/** The editors against the evidence floor (`missingEventFields`). */
export function sourceFloor(drafts: SourceDraft[]): SourceFloorState {
  return {
    hasEvidenceFile: drafts.some((d) => isEvidenceRole(d.role) && holdsFile(d)),
    roleMissing: !drafts.some((d) => isEvidenceRole(d.role)) && drafts.some(holdsFile),
    missingLink: drafts.some((d) => draftUrls(d).length === 0 && !holdsFile(d)),
  };
}

/** Whether a source file is still uploading or importing: the write waits for it. */
export function uploadsRunning(drafts: SourceDraft[]): boolean {
  return drafts.some((d) => fileRunning(d.file));
}

export const UPLOADS_RUNNING_MESSAGE = "Wait for the source files to finish uploading.";

function postedFromDraft(
  date: string,
  time: string,
  stored: { postedAt: string | null; postedAtPrecision: PostedAtPrecision } | null,
): { posted_at: string | null; posted_at_precision: PostedAtPrecision } {
  if (!date) return { posted_at: null, posted_at_precision: "instant" };
  if (!time) {
    if (
      stored?.postedAt &&
      stored.postedAtPrecision === "day" &&
      date === toDateUTC(stored.postedAt)
    ) {
      return { posted_at: stored.postedAt, posted_at_precision: "day" };
    }
    return { posted_at: `${date}T00:00:00Z`, posted_at_precision: "day" };
  }
  const combined = `${date}T${time}`;
  if (
    stored?.postedAt &&
    stored.postedAtPrecision === "instant" &&
    combined === toDatetimeLocalUTC(stored.postedAt)
  ) {
    return { posted_at: stored.postedAt, posted_at_precision: "instant" };
  }
  return { posted_at: combined, posted_at_precision: "instant" };
}

function capturedFromDraft(
  date: string,
  time: string,
  stored: string | null,
): string | null {
  if (!date) return null;
  if (!time) {
    if (stored !== null && isMidnightUTC(stored) && date === toDateUTC(stored)) {
      return stored;
    }
    return `${date}T00:00:00Z`;
  }
  const combined = `${date}T${time}`;
  if (stored !== null && combined === toDatetimeLocalUTC(stored)) {
    return stored;
  }
  return combined;
}

/** The URLs a draft posts: trimmed, blanks and repeats dropped, as the server counts them. */
export function draftUrls(draft: SourceDraft): string[] {
  return [...new Set(draft.links.map((l) => l.url.trim()).filter(Boolean))];
}

/** Whether the editor holds a capture position that is not a valid pair: half-typed,
 *  malformed or out of bounds. The write drops it, so the editor flags it. */
export function capturePositionInvalid(draft: SourceDraft): boolean {
  if (draft.captureLat.trim() === "" && draft.captureLng.trim() === "") return false;
  return coordinatePair(draft.captureLat, draft.captureLng) === null;
}

/** One editor as the write posts it. */
export function sourceCreatePayload(draft: SourceDraft): SourceCreate {
  const file = fileReference(draft.file);
  const seen = new Set<string>();
  const links: SourceCreate["links"] = [];
  for (const link of draft.links) {
    const url = link.url.trim();
    if (!url || seen.has(url)) continue;
    seen.add(url);
    const sameLink = link.stored?.url === url;
    const { posted_at, posted_at_precision } = postedFromDraft(
      link.postedDate,
      link.postedTime,
      sameLink ? link.stored : null,
    );
    links.push({
      url,
      posted_at,
      posted_at_precision,
      snapshot_url: link.snapshotUrl.trim() || null,
    });
  }
  const sourceId = draft.sourceId ?? null;
  return {
    id: sourceId ? null : draft.id,
    source_id: sourceId,
    ...(sourceId && draft.replacesDraftSourceId
      ? { replaces_draft_source_id: draft.replacesDraftSourceId }
      : {}),
    title: draft.title.trim(),
    role: draft.role,
    clips: draft.clips && draft.clips.length > 0 ? draft.clips : null,
    capture_device: draft.captureDevice,
    captured_at: capturedFromDraft(draft.capturedDate, draft.capturedTime, draft.storedCapturedAt),
    // A half-typed, malformed or out-of-bounds pair is dropped rather than refused, and the
    // editor flags it (`capturePositionInvalid`).
    capture_position: coordinatePair(draft.captureLat, draft.captureLng),
    is_graphic: draft.isGraphic,
    links,
    tag_ids: draft.tagIds,
    ...file,
  };
}

/** Whether a draft changes a source's content (ignoring `role` and `isGraphic`).
 *  Mirrors backend `events/sources.py::SourceContent`; change both. */
export function sourceContentChanged(stored: Source, draft: SourceDraft): boolean {
  const posted = sourceCreatePayload(draft);
  if (posted.media_id !== (stored.media?.id ?? null) || posted.upload_id) return true;
  if (fileRunning(draft.file) || draft.file?.state === "failed") return true;
  const position = stored.capture_position;
  const samePosition =
    position === null
      ? posted.capture_position === null
      : posted.capture_position?.lat === position.lat &&
        posted.capture_position?.lng === position.lng;
  const storedLinks = stored.links.map(
    (l) => `${l.url} ${l.posted_at} ${l.posted_at_precision} ${l.archived?.url ?? ""}`
  );
  const postedLinks = posted.links.map(
    (l) => `${l.url} ${l.posted_at} ${l.posted_at_precision ?? "instant"} ${l.snapshot_url ?? ""}`
  );
  return (
    posted.title !== stored.title ||
    posted.capture_device !== stored.capture_device ||
    posted.captured_at !== stored.captured_at ||
    !samePosition ||
    [...storedLinks].sort().join("\n") !== [...postedLinks].sort().join("\n") ||
    [...stored.tags.map((t) => t.id)].sort().join() !== [...posted.tag_ids].sort().join()
  );
}

/** The editors whose post would differ from the stored list. A copied or uploaded file, a new,
 *  attached, removed or moved source, or any changed field counts. Archived copies count too,
 *  since a pasted copy is an edit. */
export function sourcesChanged(stored: Source[], drafts: SourceDraft[]): boolean {
  if (stored.length !== drafts.length) return true;
  return drafts.some((draft, index) => {
    const source = stored[index];
    if (draft.sourceId) return true;
    if (draft.id !== source.id) return true;
    return (
      sourceContentChanged(source, draft) ||
      draft.role !== source.role ||
      !clipsEqual(source.clips, draft.clips) ||
      // The flag only rises on a stored source.
      (draft.isGraphic && !source.is_graphic)
    );
  });
}

/** Unique ids of editable owned sources in `drafts` whose content changed relative to
 *  `storedSources` (for kept sources) or `draft.attachedSnapshot` (for attached sources). */
export function modifiedOwnedSourceIds(
  drafts: SourceDraft[],
  storedSources: Source[] = [],
  currentUsername?: string | null,
): string[] {
  const storedById = new Map(storedSources.map((s) => [s.id, s]));
  const ids: string[] = [];
  const seen = new Set<string>();
  const addId = (id: string) => {
    if (!seen.has(id)) {
      seen.add(id);
      ids.push(id);
    }
  };
  for (const draft of drafts) {
    if (currentUsername !== undefined && readOnlySource(draft, currentUsername) !== null) {
      continue;
    }
    if (draft.id !== null) {
      const stored = storedById.get(draft.id);
      if (!stored || stored.head_id) continue;
      if (currentUsername !== undefined && isForeignSource(stored, currentUsername)) continue;
      if (sourceContentChanged(stored, draft)) addId(draft.id);
    } else if (draft.sourceId && draft.attachedSnapshot) {
      const snapshot = draft.attachedSnapshot;
      if (snapshot.head_id) continue;
      if (currentUsername !== undefined && isForeignSource(snapshot, currentUsername)) continue;
      if (sourceContentChanged(snapshot, draft)) addId(draft.sourceId);
    }
  }
  return ids;
}

/** Fetch deduplicated published `citing_events` across all modified owned sources in `drafts`. */
export async function fetchCitingEventsForDrafts(
  drafts: SourceDraft[],
  options: {
    storedSources?: Source[];
    excludeEventId?: string;
    currentUsername?: string | null;
  } = {},
): Promise<{ events: CitingEvent[]; sourceIdsByEvent: Record<string, string[]> }> {
  const ids = modifiedOwnedSourceIds(drafts, options.storedSources, options.currentUsername);
  if (ids.length === 0) return { events: [], sourceIdsByEvent: {} };
  const results = await Promise.allSettled(ids.map((id) => getSourceDetail(id)));
  const eventById = new Map<string, CitingEvent>();
  const sourceIdsByEvent: Record<string, string[]> = {};
  results.forEach((result, index) => {
    if (result.status !== "fulfilled") return;
    const sourceId = ids[index];
    for (const event of result.value?.citing_events ?? []) {
      if (event.id === options.excludeEventId) continue;
      if (!eventById.has(event.id)) {
        eventById.set(event.id, event);
        sourceIdsByEvent[event.id] = [];
      }
      if (!sourceIdsByEvent[event.id].includes(sourceId)) {
        sourceIdsByEvent[event.id].push(sourceId);
      }
    }
  });
  return { events: Array.from(eventById.values()), sourceIdsByEvent };
}

/** Attach `publish_event_ids` on each source payload cited by one or more `pickedEventIds`. */
export function withSourcePublishEventIds(
  sources: SourceCreate[],
  pickedEventIds: string[],
  sourceIdsByEvent: Record<string, string[]>,
): SourceCreate[] {
  if (pickedEventIds.length === 0) return sources;
  const eventsBySource = new Map<string, string[]>();
  for (const eventId of pickedEventIds) {
    for (const sourceId of sourceIdsByEvent[eventId] ?? []) {
      const list = eventsBySource.get(sourceId);
      if (list) {
        if (!list.includes(eventId)) list.push(eventId);
      } else {
        eventsBySource.set(sourceId, [eventId]);
      }
    }
  }
  return sources.map((source) => {
    const key = source.id ?? source.source_id;
    const publishIds = key ? eventsBySource.get(key) : undefined;
    return publishIds && publishIds.length > 0
      ? { ...source, publish_event_ids: publishIds }
      : source;
  });
}

/** `POST /uploads`: stage one source file before the event write that names it. A GIF stages
 *  one PNG per frame, in frame order. */
export async function uploadSourceFile(file: File): Promise<Upload[]> {
  const fd = new FormData();
  fd.append("file", file);
  return apiFetch<Upload[]>("/uploads", { method: "POST", body: fd });
}

/** `POST /uploads` with `frame_of`: stage an image captured from the staged video `videoId`. */
export async function uploadVideoFrame(file: File, videoId: string): Promise<Upload[]> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("frame_of", videoId);
  return apiFetch<Upload[]>("/uploads", { method: "POST", body: fd });
}

/** `POST /uploads` with `purpose=proof`: stage one proof image before the event write that
 *  references its `storage_url`. A GIF stages one PNG per frame, in frame order. */
export async function uploadProofImage(file: File): Promise<Upload[]> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("purpose", "proof");
  return apiFetch<Upload[]>("/uploads", { method: "POST", body: fd });
}

const X_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.x_host, "i");
const X_STATUS_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.x_status_path, "i");
const BLUESKY_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.bluesky_host, "i");
const BLUESKY_POST_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.bluesky_post_path);
const TELEGRAM_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.telegram_host, "i");
const TELEGRAM_POST_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.telegram_post_path);
const TIKTOK_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.tiktok_host, "i");
const TIKTOK_SHORT_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.tiktok_short_host, "i");
const TIKTOK_POST_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.tiktok_post_path);
const TIKTOK_SHORT_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.tiktok_short_path);
const TIKTOK_T_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.tiktok_t_path);
const FACEBOOK_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_host, "i");
const FACEBOOK_SHORT_HOST_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_short_host, "i");
const FACEBOOK_POST_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_post_path);
const FACEBOOK_SHARE_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_share_path);
const FACEBOOK_SHORT_PATH_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_short_path);
const FACEBOOK_NUMERIC_ID_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_numeric_id);
const FACEBOOK_STORY_FBID_RE = new RegExp(IMPORTABLE_LINK_PATTERNS.facebook_story_fbid);
const FACEBOOK_RESERVED = new Set<string>(FACEBOOK_RESERVED_OWNERS);

function isFacebookPostPath(parsed: URL): boolean {
  const path = parsed.pathname;
  if (path.includes("..")) return false;
  const bare = path.replace(/\/+$/, "");
  if (bare === "/watch") {
    return FACEBOOK_NUMERIC_ID_RE.test(parsed.searchParams.get("v") ?? "");
  }
  if (bare === "/photo" || bare === "/photo.php") {
    return FACEBOOK_NUMERIC_ID_RE.test(parsed.searchParams.get("fbid") ?? "");
  }
  if (bare === "/permalink.php") {
    return (
      FACEBOOK_STORY_FBID_RE.test(parsed.searchParams.get("story_fbid") ?? "") &&
      FACEBOOK_NUMERIC_ID_RE.test(parsed.searchParams.get("id") ?? "")
    );
  }
  if (FACEBOOK_SHARE_PATH_RE.test(path)) return true;
  const match = FACEBOOK_POST_PATH_RE.exec(path);
  if (!match) return false;
  const owner = match[1];
  return !owner || !FACEBOOK_RESERVED.has(owner.toLowerCase());
}

/** Matches backend `tweet_ingest/urls.is_importable_link`. */
export function isImportableLink(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url.trim());
  } catch {
    return false;
  }
  const isHttp = parsed.protocol === "http:" || parsed.protocol === "https:";
  if (!isHttp) return false;
  const { hostname: host, pathname: path } = parsed;
  if (X_HOST_RE.test(host)) return X_STATUS_PATH_RE.test(path);
  const plain = !parsed.username && !parsed.password && !parsed.port;
  if (!plain) return false;
  if (BLUESKY_HOST_RE.test(host)) return BLUESKY_POST_PATH_RE.test(path);
  if (TELEGRAM_HOST_RE.test(host)) return TELEGRAM_POST_PATH_RE.test(path);
  if (TIKTOK_SHORT_HOST_RE.test(host)) return TIKTOK_SHORT_PATH_RE.test(path);
  if (TIKTOK_HOST_RE.test(host)) return TIKTOK_POST_PATH_RE.test(path) || TIKTOK_T_PATH_RE.test(path);
  if (FACEBOOK_SHORT_HOST_RE.test(host)) return FACEBOOK_SHORT_PATH_RE.test(path);
  if (FACEBOOK_HOST_RE.test(host)) return isFacebookPostPath(parsed);
  return false;
}

/** Matches backend `tweet_ingest/urls.assist_post_url`: the posts an assist run takes files from. */
export function isAssistLink(url: string): boolean {
  if (!isImportableLink(url)) return false;
  const host = new URL(url.trim()).hostname;
  return (
    X_HOST_RE.test(host) ||
    TELEGRAM_HOST_RE.test(host) ||
    TIKTOK_HOST_RE.test(host) ||
    TIKTOK_SHORT_HOST_RE.test(host) ||
    FACEBOOK_HOST_RE.test(host) ||
    FACEBOOK_SHORT_HOST_RE.test(host)
  );
}

/** `namedPosts` adds the text of the posts the post quotes and links to `post_text`. */
export function importSourceFile(
  url: string,
  index: number,
  namedPosts = false
): Promise<LinkUpload> {
  return apiFetch<LinkUpload>("/uploads/from-link", {
    method: "POST",
    body: JSON.stringify({ url, index, named_posts: namedPosts }),
  });
}

/** The stored proof images of the event a form edits: its id and their URLs, in proof order. */
export interface ProofImages {
  eventId: string;
  urls: string[];
}

/** The proof images an editor offers for its slot: while no direct or indirect source holds a
 *  file, on a direct or indirect editor, and on the editor holding a copied one, to pick
 *  another. */
export function proofImagesFor(
  draft: SourceDraft,
  drafts: SourceDraft[],
  proofImages: ProofImages | undefined
): string[] {
  if (!proofImages) return [];
  const copied = draft.file?.state === "copying" || (draft.file?.state === "staged" && !!draft.file.proof);
  const gap = isEvidenceRole(draft.role) && !sourceFloor(drafts).hasEvidenceFile;
  return copied || gap ? proofImages.urls : [];
}

/** `POST /uploads/from-proof`: stage a copy of a stored proof image as a source file. */
export function stageProofImage(eventId: string, url: string): Promise<Upload> {
  return apiFetch<Upload>("/uploads/from-proof", {
    method: "POST",
    body: JSON.stringify({ event_id: eventId, url }),
  });
}

/** `POST /sources/check` for an editor of an imagery capture device: what the source would read
 *  once saved, from the fields the check reads. */
export function checkSource(
  draft: SourceDraft & { captureDevice: ImageryDevice }
): Promise<SourceCheck> {
  const { captured_at, links } = sourceCreatePayload(draft);
  return apiFetch<SourceCheck>("/sources/check", {
    method: "POST",
    body: JSON.stringify({
      capture_device: draft.captureDevice,
      captured_at,
      links: links.map(({ url, snapshot_url }) => ({ url, snapshot_url })),
    }),
  });
}

/** The form sentence for each source error code an event write can answer. */
const SOURCE_ERROR_MESSAGES = {
  source_required: "Add a direct or indirect source.",
  source_file_required: "Add a file to a direct or indirect source.",
  source_link_required: "Every source needs a URL or a file.",
  invalid_source_url: "A source URL is not a valid http or https link.",
  too_many_sources: `An event holds at most ${MAX_SOURCES_PER_EVENT} sources.`,
  too_many_source_links: `A source holds at most ${MAX_LINKS_PER_SOURCE} URLs.`,
  invalid_coordinates: `A position is out of range: latitude runs from ${LAT_MIN} to ${LAT_MAX}, longitude from ${LNG_MIN} to ${LNG_MAX}.`,
  source_not_found: "A source changed since this form loaded. Reload the page and try again.",
  source_in_use: "Remove this source from your events before deleting it.",
  source_media_not_found:
    "A source file changed since this form loaded. Reload the page and try again.",
  upload_not_found: "A staged file upload was not found. Remove the file and upload it again.",
  upload_expired: "A staged file upload expired. Remove the file and upload it again.",
  too_many_uploads:
    "You have too many staged files waiting to be used. Submit the forms that use them, or wait a day for them to expire.",
  conflict_required: "Pick at least one conflict.",
} satisfies Partial<Record<ErrorCode, string>>;

/** A `useMutation` `onError` for every event write: a source error code reads as its form
 *  sentence; anything else keeps the server's message. */
export function sourceWriteError(err: unknown): string | undefined {
  const messages: Partial<Record<ErrorCode, string>> = SOURCE_ERROR_MESSAGES;
  return err instanceof ApiError && err.code ? messages[err.code] : undefined;
}

/** A source upload's refusal as the file slot prints it. */
export function uploadError(err: unknown): string {
  if (err instanceof ApiError && err.code === "too_many_uploads") {
    return SOURCE_ERROR_MESSAGES.too_many_uploads;
  }
  return errorMessage(err, "The upload failed. Try again.");
}

export function createSourcePayload(draft: SourceDraft): SourceCreateRequest {
  const {
    id: _id,
    source_id: _sourceId,
    role: _role,
    media_id: _mediaId,
    publish_event_ids: _publishEventIds,
    replaces_draft_source_id: _replacesDraftSourceId,
    ...rest
  } = sourceCreatePayload(draft);
  return rest;
}

export function updateSourcePayload(
  draft: SourceDraft,
  initial: SourceDetail,
): SourceUpdateRequest {
  const {
    id: _id,
    source_id: _sourceId,
    role: _role,
    media_id: _mediaId,
    publish_event_ids: _publishEventIds,
    replaces_draft_source_id: _replacesDraftSourceId,
    upload_id,
    ...rest
  } = sourceCreatePayload(draft);
  const removeMedia = initial.media !== null && draft.file === null;
  return {
    ...rest,
    ...(upload_id ? { upload_id } : {}),
    remove_media: removeMedia,
  };
}

export function listSources(
  params: {
    q?: string;
    scope?: "mine" | "public";
    captureDevice?: string;
    author?: string;
    isDraft?: boolean;
    limit?: number;
    offset?: number;
  } = {},
  signal?: AbortSignal,
): Promise<SourceListResponse> {
  const qs = new URLSearchParams();
  if (params.q?.trim()) qs.set("q", params.q.trim());
  if (params.scope) qs.set("scope", params.scope);
  if (params.captureDevice) qs.set("capture_device", params.captureDevice);
  if (params.author) qs.set("author", params.author);
  if (params.isDraft !== undefined) qs.set("is_draft", String(params.isDraft));
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return apiFetch<SourceListResponse>(`/sources${query ? `?${query}` : ""}`, { signal });
}

export function userSourcesPath(username: string, limit = 5): string {
  return `${userPath(username)}/sources?limit=${limit}`;
}

export function createSource(
  payload: SourceCreateRequest,
): Promise<SourceDetail> {
  return apiFetch<SourceDetail>("/sources", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateSource(
  id: string,
  payload: SourceUpdateRequest,
): Promise<SourceDetail> {
  return apiFetch<SourceDetail>(`/sources/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** `POST /sources/{id}/duplicate`: a source the caller owns, holding the content of the version
 *  `id` names. */
export function duplicateSource(id: string): Promise<SourceDetail> {
  return apiFetch<SourceDetail>(`/sources/${encodeURIComponent(id)}/duplicate`, {
    method: "POST",
  });
}

export function getSourceDetail(id: string): Promise<SourceDetail> {
  return apiFetch<SourceDetail>(`/sources/${encodeURIComponent(id)}`);
}

export function deleteSource(id: string): Promise<void> {
  return apiFetch<void>(`/sources/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function probeSources(
  body: SourceProbeRequest,
  signal?: AbortSignal,
): Promise<SourceProbeResponse> {
  return apiFetch<SourceProbeResponse>("/sources/probe", {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });
}

/** The source as the version selector addresses it: the versions its detail lists, each one a
 *  page of its own. */
export function sourceVersioned(
  source: Pick<SourceDetail, "id" | "head_id" | "versions">,
): VersionedRecord {
  const stored = source.versions.map((version) => version.version_no);
  const idOf = new Map(source.versions.map((version) => [version.version_no, version.id]));
  return {
    latest: stored[0],
    first: stored.includes(0) ? 0 : 1,
    stored,
    label: (number) => (number === 0 ? "Draft" : `v${number}`),
    href: (number) => sourceHref(idOf.get(number) ?? ""),
    historyHref: sourceHistoryHref(source.head_id ?? source.id),
  };
}

/** The versions of the source newest first, as the history page lists them. */
export function sourceVersions(source: SourceDetail): VersionEntry<null>[] {
  const headId = source.head_id ?? source.id;
  return source.versions.map((version) => ({
    number: version.version_no,
    current: version.id === headId,
    view: null,
    editor: source.owner,
    createdAt: version.updated_at,
    note: version.note,
    redacted: false,
    changed: version.changed_fields
      ? version.changed_fields.map((field) => SOURCE_FIELDS[field].label)
      : null,
  }));
}

/** The version of the source on screen, as the version banner reads it: its owner wrote every
 *  version, on the date the version's content was saved, with the note of that write. */
export function sourceVersion(source: SourceDetail): VersionEntry<null> {
  return {
    number: source.version_no,
    current: source.head_id === null,
    view: null,
    editor: source.owner,
    createdAt: source.updated_at,
    note: source.versions.find((version) => version.id === source.id)?.note ?? null,
    redacted: false,
    changed: null,
  };
}
