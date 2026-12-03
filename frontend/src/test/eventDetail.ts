import type { Source, StandaloneSourceListItem } from "@/lib/sources";
import { ANA } from "./auth";
import type { EventDetail, EventSnapshot, EventVersion } from "@/types";

/** The default event's owner, and a second analyst, as a version's editor carries them. */
export const OWNER = { id: "u1", username: "ana", avatar_url: null };
export const BOB = { id: "u2", username: "bob", avatar_url: null };

/** A direct source with one link and no file, changed by `overrides`. */
export const source = (overrides: Partial<Source> = {}): Source => ({
  id: "s1",
  title: "",
  role: "direct",
  capture_device: null,
  captured_at: null,
  capture_position: null,
  is_graphic: false,
  links: [
    {
      url: "https://t.me/channel/12345",
      posted_at: null,
      posted_at_precision: "instant",
      archived: null,
    },
  ],
  tags: [],
  media: null,
  warnings: [],
  version_no: 1,
  head_id: null,
  current_version_no: null,
  owner: OWNER,
  ...overrides,
});

/** One standalone source list row, built on `source()` for picker and reuse tests. */
export const standaloneSourceItem = (
  overrides: Partial<StandaloneSourceListItem> = {},
): StandaloneSourceListItem => ({
  ...source({ role: null }),
  owner: OWNER,
  is_standalone: true,
  duplicated_from_source_id: null,
  created_at: "2026-06-01T10:00:00Z",
  updated_at: "2026-06-01T10:00:00Z",
  event_citation_count: 0,
  case_citation_count: 0,
  hidden_at: null,
  ...overrides,
});

/** A geolocated event with every optional field empty and one URL-only source, changed by
 *  `overrides`. */
export const eventDetail = (
  id: string,
  title: string,
  overrides: Partial<EventDetail> = {},
): EventDetail => ({
  id,
  title,
  coords: { lat: 49.71, lng: 37.616 },
  occurred_date: "2026-03-14",
  occurred_time: null,
  status: "geolocated",
  version_no: 1,
  is_graphic: false,
  close_reason: null,
  before_closed_status: null,
  origin: "manual",
  origin_url: null,
  owner: ANA,
  tags: [],
  conflicts: [],
  sources: [source()],
  proof: null,
  created_at: "2026-03-15T10:00:00Z",
  hidden_at: null,
  geolocated_at: "2026-03-15T10:00:00Z",
  closed_at: null,
  thumbnail: null,
  requested_by: null,
  geolocators: [],
  ...overrides,
});

type SnapshotSource = NonNullable<EventSnapshot["sources"]>[number];

/** One source as `services/versions.source_entry` files it in a snapshot. */
export const snapshotSource = (s: Source): SnapshotSource => ({
  title: s.title,
  role: s.role,
  capture_device: s.capture_device,
  captured_at: s.captured_at,
  capture_position: s.capture_position,
  is_graphic: s.is_graphic,
  links: s.links.map((l) => ({
    url: l.url,
    posted_at: l.posted_at,
    posted_at_precision: l.posted_at_precision,
    snapshot_url: l.archived?.url ?? null,
    archive_provider: l.archived?.provider ?? null,
    archived_at: l.archived?.archived_at ?? null,
  })),
  tags: s.tags,
  media: s.media,
});

/** A filed version row with explicit snapshot and optional metadata overrides. */
export const eventVersion = (
  versionNo: number,
  snapshot: EventSnapshot,
  extra: Partial<EventVersion> = {},
): EventVersion => ({
  id: `v${versionNo}`,
  version_no: versionNo,
  edited_by: null,
  note: null,
  created_at: `2026-06-0${versionNo + 1}T10:00:00Z`,
  redacted: false,
  snapshot,
  ...extra,
});

/** A filed version of `event` whose snapshot holds the event's own fields, changed by
 *  `overrides` (snapshot keys as `services/versions.build_snapshot` files them). */
export const filedVersion = (
  event: EventDetail,
  versionNo: number,
  overrides: Partial<EventSnapshot> = {},
  meta: Partial<Omit<EventVersion, "snapshot" | "version_no">> = {},
): EventVersion =>
  eventVersion(
    versionNo,
    {
      title: event.title,
      coords: event.coords,
      occurred_date: event.occurred_date,
      occurred_time: event.occurred_time,
      sources: event.sources.map(snapshotSource),
      tags: event.tags,
      conflicts: event.conflicts,
      proof: event.proof,
      proof_media: [],
      ...overrides,
    },
    { created_at: "2026-03-16T10:00:00Z", ...meta },
  );
