"use client";

import dynamic from "next/dynamic";
import type { EventDetail } from "@/types";
import { formatDate, hhmm } from "@/lib/format";
import { conflictLabel } from "@/lib/conflicts";
import { EVENT_FIELDS, provenanceLabel } from "@/lib/eventMeta";
import { creditProps } from "@/lib/geolocatorCredit";
import { LocationCard } from "@/components/records/LocationCard";
import { renderProof } from "@/components/records/ProofBody";
import { RECORD_SECTIONS, type RecordSlot } from "@/components/records/SectionHeader";
import { eventHref } from "@/lib/routes";
import { OriginBadge } from "@/components/event/OriginBadge";
import { StatusBadge } from "@/components/event/StatusBadge";
import { SourceBlocks, sourceVersionPills } from "@/components/sources/SourceBlock";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Card } from "@/components/ui/Card";
import { DetailCard, DetailPills, DetailRow } from "@/components/ui/DetailRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import type { EventLayoutSlots } from "@/components/event/EventLayout";
import type { MapPanelContent } from "@/components/map/MapSidePanel";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const omitEmptyRequestProof = (geo: EventDetail): boolean =>
  !geo.proof && geo.status === "requested";

/** The Location slot of the event and version pages, or null when no coordinates are set. */
export function eventLocation(geo: EventDetail): RecordSlot | null {
  const coords = geo.coords;
  if (!coords) return null;
  return {
    content: (
      <LocationCard
        coords={coords}
        map={
          <PointMap
            point={coords}
            id={geo.id}
            detected={geo.status === "detected"}
          />
        }
      />
    ),
  };
}

/** The map panel's filling: the credited byline under the title, every source with `thumbnail`
 * media, bare rows with no request-trace row, the proof last. The author is in the panel's
 * header, so no row repeats it. */
export function eventPanelContent(geo: EventDetail): MapPanelContent {
  return {
    title: geo.title,
    href: eventHref(geo.id),
    byline: <AuthorByline {...creditProps(geo)} size="xs" avatar />,
    sources: geo.sources,
    coords: geo.coords,
    details: <DetailRows geo={geo} compact />,
    footer: omitEmptyRequestProof(geo) ? null : <ProofBlock geo={geo} compact />,
  };
}

/**
 * The same fields as `eventPanelContent`, for `EventShell`'s body on the event, version and request
 * pages: the sources as a sideways row with `hero` media, then the proof, in the main column;
 * `location`, then the Details card with the request-trace row, in the side column. One home for
 * the field set, so the panel and the pages can't drift.
 */
export function eventPageSlots(geo: EventDetail, location?: RecordSlot | null): EventLayoutSlots {
  return {
    sources: (
      <SourceBlocks
        sources={geo.sources}
        alt={geo.title}
        extras={(source) => ({ actions: sourceVersionPills(source) })}
      />
    ),
    proof: omitEmptyRequestProof(geo) ? null : { content: <ProofBlock geo={geo} compact={false} /> },
    details: { content: <DetailRows geo={geo} compact={false} /> },
    location,
  };
}

function DetailRows({ geo, compact }: { geo: EventDetail; compact: boolean }) {
  const sourceClass = compact ? "" : "text-sm";
  const showOrigin = geo.origin !== "manual" || geo.origin_url !== null;
  const isBotRequest = Boolean(geo.requested_by && geo.origin_url);

  const rows = (
    <>
      <DetailRow {...EVENT_FIELDS.status} compact={compact}>
        <StatusBadge status={geo.status} />
      </DetailRow>
      {/* The closer's free-text reason and closing day stay publicly visible on a closed row (why a
          request was withdrawn, a draft discarded or a geolocation retracted), on every surface
          that renders one. */}
      {geo.status === "closed" && geo.close_reason && (
        <DetailRow {...EVENT_FIELDS.close_reason} compact={compact} align="start">
          <span
            className={`${compact ? "" : "text-sm"} text-neutral-300 whitespace-pre-wrap text-right`}
          >
            {geo.close_reason}
          </span>
        </DetailRow>
      )}
      {geo.closed_at && (
        <DetailRow {...EVENT_FIELDS.closed_at} compact={compact} value={formatDate(geo.closed_at)} />
      )}
      {showOrigin && (
        <DetailRow
          {...EVENT_FIELDS.origin}
          label={provenanceLabel(isBotRequest)}
          compact={compact}
          align="center"
        >
          <OriginBadge
            origin={isBotRequest ? null : geo.origin}
            url={isBotRequest || geo.origin === "manual" ? geo.origin_url : null}
            className={sourceClass}
          />
        </DetailRow>
      )}
      <DetailRow
        {...EVENT_FIELDS.occurred_date}
        compact={compact}
        value={geo.occurred_date ? formatDate(geo.occurred_date) : "Unknown"}
      />
      {/* Time-of-day gets its own row: it can be known without the day (an hour from sun position or
          shadows), so it must show even when the date is "Unknown". Only when set. */}
      {geo.occurred_time && (
        <DetailRow
          {...EVENT_FIELDS.occurred_time}
          compact={compact}
          value={`${hhmm(geo.occurred_time)} UTC`}
        />
      )}
      {/* The two dates read as one block: event, then submitted. */}
      <DetailRow
        {...EVENT_FIELDS.created_at}
        compact={compact}
        value={formatDate(geo.created_at)}
      />
      {geo.conflicts.length > 0 && (
        <DetailRow {...EVENT_FIELDS.conflicts} compact={compact} align="start">
          <DetailPills
            items={geo.conflicts.map((c) => ({ id: c.id, name: conflictLabel(c) }))}
            compact={compact}
          />
        </DetailRow>
      )}
      {geo.tags.length > 0 && (
        <DetailRow {...EVENT_FIELDS.tags} compact={compact} align="start">
          <DetailPills items={geo.tags} compact={compact} />
        </DetailRow>
      )}
      {/* The trace belongs to the full page. Fulfilment is a lifecycle move on this row, so the
          trace is who opened the request (`requested_by`). */}
      {!compact && geo.requested_by && (
        <DetailRow {...EVENT_FIELDS.requested_by} compact={compact}>
          <AuthorByline author={geo.requested_by} prefix={false} className="text-sm" />
        </DetailRow>
      )}
    </>
  );

  return compact ? rows : <DetailCard>{rows}</DetailCard>;
}

function ProofBlock({ geo, compact }: { geo: EventDetail; compact: boolean }) {
  if (omitEmptyRequestProof(geo)) return null;
  // A proof body carries pasted URLs; a full-URL link text is one unbreakable token that scrolled the
  // page sideways on a phone without an anywhere-break. One wrapper for both the page and the map
  // panel, so neither regresses alone.
  const body = geo.proof ? (
    <div className="text-sm text-neutral-300 leading-relaxed [overflow-wrap:anywhere]">
      {renderProof(geo.proof, { gateImages: geo.is_graphic })}
    </div>
  ) : (
    <p className="text-sm text-neutral-500 italic">No proof provided</p>
  );

  if (compact) {
    return (
      <div className="pt-2 border-t border-neutral-800">
        <SectionEyebrow as="h3" margin="sm" {...RECORD_SECTIONS.proof} />
        {body}
      </div>
    );
  }
  return <Card dense>{body}</Card>;
}
