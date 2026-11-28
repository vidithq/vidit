"use client";

import type { EventDetail } from "@/types";
import { formatDate, hhmm } from "@/lib/format";
import { conflictLabel } from "@/lib/conflicts";
import { EVENT_FIELDS, provenanceLabel } from "@/lib/events";
import { creditProps } from "@/lib/geolocatorCredit";
import {
  CONFIDENCE_LABELS,
  CONFIDENCE_TONES,
  PROOF_POINT_ROLE_LABELS,
  secondaryEventTimes,
  TIME_ROLE_LABELS,
} from "@/lib/osaFields";
import { renderProof } from "@/lib/proof";
import { eventHref } from "@/lib/routes";
import { CoordinateValue } from "@/components/event/CoordinateActions";
import { EventLocationMetaRows } from "@/components/event/EventLocation";
import {
  OsaLicenseValue,
  OsaOriginValue,
  OsaTopicsValue,
  OsaWithdrawnBanner,
} from "@/components/osa/OsaMetadata";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { StatusBadge } from "@/components/event/StatusBadge";
import { SourceBlocks } from "@/components/sources/SourceBlock";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { DetailCard, DetailPills, DetailRow } from "@/components/ui/DetailRow";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { EVENT_SECTIONS, type EventLayoutSlots, type EventSlot } from "@/components/event/EventLayout";
import { ProofSection } from "@/components/ui/ProofSection";
import type { MapPanelContent } from "@/components/map/MapSidePanel";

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
    locationRows: <EventLocationMetaRows geo={geo} compact />,
    details: <DetailRows geo={geo} compact />,
    footer: <ProofBlock geo={geo} compact />,
  };
}

/**
 * The same fields as `eventPanelContent`, for `EventShell`'s body on the event, version and request
 * pages: the sources as a sideways row with `hero` media, then the proof, in the main column;
 * `location`, then the Details card with the request-trace row, in the side column. One home for
 * the field set, so the panel and the pages can't drift.
 */
export function eventPageSlots(geo: EventDetail, location?: EventSlot | null): EventLayoutSlots {
  return {
    sources: <SourceBlocks sources={geo.sources} alt={geo.title} />,
    proof: { content: <ProofBlock geo={geo} compact={false} /> },
    details: { content: <DetailRows geo={geo} compact={false} /> },
    location,
  };
}

function DetailRows({ geo, compact }: { geo: EventDetail; compact: boolean }) {
  const sourceClass = compact ? "" : "text-sm";
  const extraTimes = secondaryEventTimes(geo);
  const topics = geo.topics ?? [];

  const rows = (
    <>
      {compact && geo.withdrawn && <OsaWithdrawnBanner withdrawn={geo.withdrawn} compact />}
      <DetailRow {...EVENT_FIELDS.status} compact={compact}>
        <StatusBadge status={geo.status} />
      </DetailRow>
      {/* The closer's free-text reason and closing day stay publicly visible on a closed row (why a
          request was withdrawn, a detection rejected or a geolocation retracted), on every surface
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
      {extraTimes.length > 0 && (
        <DetailRow label="Times" compact={compact} align="start">
          <ul className="space-y-1 text-right">
            {extraTimes.map((entry) => (
              <li key={entry.id} className="flex flex-wrap items-center justify-end gap-1.5">
                <span className={`${compact ? "text-xs" : "text-sm"} text-neutral-400`}>
                  {TIME_ROLE_LABELS[entry.role]}
                </span>
                <span className={`${compact ? "text-xs" : "text-sm"} font-mono text-neutral-200`}>
                  {entry.value}
                </span>
                {entry.confidence && (
                  <Pill tone={CONFIDENCE_TONES[entry.confidence]}>
                    {CONFIDENCE_LABELS[entry.confidence]}
                  </Pill>
                )}
              </li>
            ))}
          </ul>
        </DetailRow>
      )}
      {/* The two dates read as one block: event, then submitted. */}
      <DetailRow
        {...EVENT_FIELDS.created_at}
        compact={compact}
        value={formatDate(geo.created_at)}
      />
      {/* The post a machine import read this row from, distinct from the sources (where the footage was posted). */}
      {geo.detected_from_url && (
        <DetailRow
          {...EVENT_FIELDS.detected_from}
          label={provenanceLabel(!!geo.requested_by)}
          compact={compact}
        >
          <span className="flex min-w-0 items-baseline justify-end">
            <SourceLabel
              url={geo.detected_from_url}
              variant="link"
              className={sourceClass}
            />
          </span>
        </DetailRow>
      )}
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
      {topics.length > 0 && (
        <DetailRow label="Topics" compact={compact} align="start">
          <OsaTopicsValue topics={topics} compact={compact} />
        </DetailRow>
      )}
      {geo.license && (
        <DetailRow label="License" compact={compact}>
          <OsaLicenseValue license={geo.license} compact={compact} />
        </DetailRow>
      )}
      {geo.origin && (
        <DetailRow label="Origin" compact={compact}>
          <OsaOriginValue origin={geo.origin} compact={compact} />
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

function ProofPointsList({ geo, compact }: { geo: EventDetail; compact: boolean }) {
  const points = geo.proof_points ?? [];
  if (points.length === 0) return null;
  return (
    <div className={compact ? "mt-3 space-y-1.5 border-t border-neutral-800 pt-2" : "mt-4 space-y-2 border-t border-neutral-800 pt-3"}>
      <SectionEyebrow as="h4" margin="none" title="Proof points" />
      <ul className="space-y-1.5" aria-label="Proof points">
        {points.map((point) => (
          <li key={point.id} className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="flex flex-wrap items-center gap-1.5">
              <Pill tone="neutral">{PROOF_POINT_ROLE_LABELS[point.role]}</Pill>
              {point.label && <span className="text-neutral-200">{point.label}</span>}
              {point.confidence && (
                <Pill tone={CONFIDENCE_TONES[point.confidence]}>
                  {CONFIDENCE_LABELS[point.confidence]}
                </Pill>
              )}
            </span>
            <CoordinateValue lat={point.lat} lng={point.lng} compact />
          </li>
        ))}
      </ul>
    </div>
  );
}

function ProofBlock({ geo, compact }: { geo: EventDetail; compact: boolean }) {
  // A proof body carries pasted URLs; a full-URL link text is one unbreakable token that scrolled the
  // page sideways on a phone without an anywhere-break. One wrapper for both the page and the map
  // panel, so neither regresses alone.
  const body = (
    <>
      {geo.proof ? (
        <div className="text-sm text-neutral-300 leading-relaxed [overflow-wrap:anywhere]">
          {renderProof(geo.proof, { gateImages: geo.is_graphic })}
        </div>
      ) : (
        <p className="text-sm text-neutral-500 italic">No proof provided</p>
      )}
      <ProofPointsList geo={geo} compact={compact} />
    </>
  );

  if (compact) {
    return (
      <div className="pt-2 border-t border-neutral-800">
        <SectionEyebrow as="h3" margin="sm" {...EVENT_SECTIONS.proof} />
        {body}
      </div>
    );
  }
  return <ProofSection>{body}</ProofSection>;
}
