import { StatusBadge } from "@/components/event/StatusBadge";
import { DraftPill } from "@/components/records/RecordBadges";
import { SiteKindPill } from "@/components/sites/SiteBadges";
import { Highlighted, ITEM_KINDS, type ItemData, type ItemKind } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import {
  ASSIST_MODE_LABELS,
  assistRunDisplayTitle,
  assistStatusBadge,
  formatAssistDuration,
  type AssistRunListItem,
} from "@/lib/assist";
import type { AnalystRef } from "@/lib/search";
import {
  caseHref,
  caseSpanLabel,
  eventCountLabel,
  type CaseCoverTile,
} from "@/lib/cases";
import { formatDate, safeHostname } from "@/lib/format";
import { creditProps } from "@/lib/geolocatorCredit";
import type { DisplayMedia } from "@/lib/mediaUrls";
import { assistRunHref, eventHref, profileHref, sourceHref } from "@/lib/routes";
import { siteHref, type SiteKind } from "@/lib/sites";
import {
  captureDeviceLabel,
  sourceCitationLabel,
  sourceDisplayTitle,
  type Source,
  type SourceListItem,
} from "@/lib/sources";
import type { AuthorRef, EventStatus, SearchHit, SearchHitType } from "@/types";

/** The fields of an event every list payload carries; the others are optional. */
interface ItemEvent {
  id: string;
  title: string;
  /** Absent on a payload that only holds located events, which then carries no badge. */
  status?: EventStatus;
  occurred_date?: string | null;
  media?: DisplayMedia | null;
  is_graphic?: boolean;
  owner?: AuthorRef;
  geolocators?: AuthorRef[];
}

/** An event: its lifecycle status as the badge, and its credit line as the analyst. */
export function eventItem(event: ItemEvent): ItemData {
  return {
    kind: "event",
    title: event.title,
    media: { file: event.media, isGraphic: event.is_graphic },
    date: event.occurred_date ? formatDate(event.occurred_date) : null,
    analyst: event.owner
      ? event.geolocators
        ? creditProps({ owner: event.owner, geolocators: event.geolocators })
        : { author: event.owner }
      : null,
    badge: event.status && <StatusBadge status={event.status} />,
    href: eventHref(event.id),
  };
}

interface ItemSite {
  id: string;
  name: string;
  kind: SiteKind;
  media?: DisplayMedia | null;
  last_source?: { captured_at: string } | null;
  owner?: AuthorRef | null;
}

/** A site: its picture, the capture date of its latest source, its owner, and its kind as the
 *  badge. */
export function siteItem(site: ItemSite): ItemData {
  return {
    kind: "site",
    title: site.name,
    media: { file: site.media },
    date: site.last_source ? formatDate(site.last_source.captured_at) : null,
    analyst: site.owner ? { author: site.owner } : null,
    badge: <SiteKindPill kind={site.kind} />,
    href: siteHref(site.id),
  };
}

export interface ItemCase {
  id: string;
  title: string;
  cover: CaseCoverTile[];
  event_count: number;
  first_date?: string | null;
  last_date?: string | null;
  owner?: AuthorRef;
}

/** A case: its mosaic, the span its events cover, its owner, and its size as the badge. */
export function caseItem(caseRecord: ItemCase): ItemData {
  return {
    kind: "case",
    title: caseRecord.title,
    media: { cover: caseRecord.cover },
    date: caseSpanLabel(caseRecord.first_date ?? null, caseRecord.last_date ?? null),
    analyst: caseRecord.owner ? { author: caseRecord.owner } : null,
    badge: <Pill tone="neutral">{eventCountLabel(caseRecord.event_count)}</Pill>,
    href: caseHref(caseRecord.id),
  };
}

export type ItemSource = Pick<Source, "id" | "title" | "links"> &
  Partial<Pick<Source, "capture_device" | "media" | "is_graphic" | "owner" | "is_draft">> &
  Partial<
    Pick<SourceListItem, "created_at" | "event_citation_count" | "case_citation_count">
  >;

/** A source: its media preview, capture device, author, Draft pill when v0, and citation count. */
export function sourceItem(source: ItemSource): ItemData {
  const title = sourceDisplayTitle(source);
  const host = source.links[0]?.url ? safeHostname(source.links[0].url) : null;
  const device = captureDeviceLabel({
    capture_device: source.capture_device ?? null,
    media: source.media ?? null,
  });
  const extra: (string | null)[] = [];
  if (device) extra.push(device);
  if (host && host !== title) extra.push(host);
  const eventCount = source.event_citation_count ?? 0;
  const caseCount = source.case_citation_count ?? 0;
  const hasCitations = eventCount > 0 || caseCount > 0;
  const badge =
    source.is_draft || hasCitations ? (
      <>
        {source.is_draft && <DraftPill />}
        {hasCitations && <Pill tone="neutral">{sourceCitationLabel(eventCount, caseCount)}</Pill>}
      </>
    ) : undefined;
  return {
    kind: "source",
    title,
    media: { file: source.media, isGraphic: source.is_graphic },
    date: source.created_at ? formatDate(source.created_at) : null,
    analyst: source.owner ? { author: source.owner } : null,
    extra,
    badge,
    href: sourceHref(source.id),
  };
}

/** The item kind of each `GET /search` type. */
const SEARCH_TYPE_KINDS: Record<SearchHitType, ItemKind> = {
  event: "event",
  site: "site",
  case: "case",
  source: "source",
  user: "analyst",
};

/** The name of a search type's section and of its Show chip: *Events*, *Sites*, *Analysts*. */
export function searchTypeLabel(type: SearchHitType): string {
  return ITEM_KINDS[SEARCH_TYPE_KINDS[type]].plural;
}

/** One hit of `GET /search`, with the words the query matched marked in its title. */
export function searchHitItem(hit: SearchHit): ItemData {
  switch (hit.type) {
    case "event":
      return {
        ...eventItem({ ...hit, media: hit.media[0] }),
        highlight: hit.title_highlight,
      };
    case "site":
      return { ...siteItem({ ...hit, media: hit.media[0] }), highlight: hit.name_highlight };
    case "case":
      return caseItem(hit);
    case "source":
      return {
        ...sourceItem(hit),
        highlight: hit.title.trim() ? hit.title_highlight : undefined,
      };
    case "user":
      return {
        kind: "analyst",
        title: hit.username,
        highlight: hit.username_highlight,
        media: { avatar: { src: hit.avatar_url, name: hit.username } },
        extra: [hit.bio_highlight && <Highlighted value={hit.bio_highlight} />],
        href: profileHref(hit.username),
      };
  }
}

/** An analyst a picker offers: the picture and the username. */
export function analystItem(analyst: AnalystRef): ItemData {
  return {
    kind: "analyst",
    title: analyst.username,
    media: {
      avatar: { src: analyst.avatar_url, name: analyst.username },
    },
    extra: [],
  };
}

/** A public geolocation assist run: thumbnail, mode, date, duration, and status pill. */
export function assistRunItem(
  run: AssistRunListItem,
  options?: { showAuthor?: boolean },
): ItemData {
  const badge = assistStatusBadge(run.status, run.outcome, run.mode);
  const duration = formatAssistDuration(run.duration_s);
  const extra: string[] = [ASSIST_MODE_LABELS[run.mode]];
  if (duration) extra.push(duration);
  const mediaFile =
    run.source_media_url && run.source_media_kind === "video"
      ? { storage_url: run.source_media_url, kind: "video" as const, role: "source" as const }
      : run.thumbnail_url
        ? {
            storage_url: run.thumbnail_url,
            kind: "image" as const,
            role: "source" as const,
            hasDerivatives: false,
          }
        : run.source_media_url && run.source_media_kind
          ? {
              storage_url: run.source_media_url,
              kind: run.source_media_kind,
              role: "source" as const,
              hasDerivatives: false,
            }
          : null;
  return {
    kind: "assist",
    title: assistRunDisplayTitle(run),
    media: mediaFile ? { file: mediaFile } : undefined,
    date: formatDate(run.created_at),
    analyst: options?.showAuthor ? { author: run.author } : null,
    extra,
    badge: <Pill tone={badge.tone}>{badge.label}</Pill>,
    href: assistRunHref(run.id),
  };
}
