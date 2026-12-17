"use client";

import Link from "next/link";

import { CoordinateValue } from "@/components/records/CoordinateActions";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import {
  ASSIST_MODE_LABELS,
  ASSIST_SOURCE_KIND_LABELS,
  type AssistRunRead,
} from "@/lib/assist";
import { formatDate, formatDistance, safeHostname } from "@/lib/format";
import { sourceHref } from "@/lib/routes";

/**
 * Recap of the analyst's submitted inputs on `/assist/[id]`. Pass `wide` in the main column so
 * the preview image sits beside the metadata rows (`DetailCard leadBeside`), matching `SourceBlock`.
 */
export function AssistSubmittedInputCard({
  run,
  durationLabel,
  wide = false,
}: {
  run: AssistRunRead;
  durationLabel?: string | null;
  wide?: boolean;
}) {
  const polygonCorners =
    run.search_area?.kind === "polygon"
      ? Math.max(0, (run.search_area.coordinates[0]?.length ?? 1) - 1)
      : 0;

  const leadMedia =
    run.source_media_url && run.source_media_kind === "video" ? (
      <div className="overflow-hidden rounded-lg border border-neutral-700 bg-neutral-950">
        <VideoPlayer
          src={run.source_media_url}
          source={{ src: run.source_media_url, filename: `assist-${run.id}-source.mp4` }}
          title="Source video"
          compact
          className="aspect-video w-full"
        />
      </div>
    ) : run.source_media_url && run.source_media_kind === "image" ? (
      <div className="overflow-hidden rounded-lg border border-neutral-700 bg-neutral-900">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={run.source_media_url}
          alt="Source media"
          className="aspect-video w-full object-cover"
        />
      </div>
    ) : run.thumbnail_url ? (
      <div className="overflow-hidden rounded-lg border border-neutral-700 bg-neutral-900">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={run.thumbnail_url}
          alt="Source media"
          className="aspect-video w-full object-cover"
        />
      </div>
    ) : undefined;

  return (
    <section>
      <SectionEyebrow title="Source" />
      <DetailCard label="Source" leadBeside={wide} lead={leadMedia}>
        <DetailRow label="Mode" value={ASSIST_MODE_LABELS[run.mode]} />
        <DetailRow label="Submitted" value={formatDate(run.created_at)} />
        {durationLabel && <DetailRow label="Duration" value={durationLabel} />}
        <DetailRow label="Source">
          {run.source_kind === "source" && run.source_id ? (
            <Link
              href={sourceHref(run.source_id)}
              className={`text-right text-sm ${TEXT_LINK}`}
            >
              Vidit source
            </Link>
          ) : run.source_url ? (
            <OutboundLink
              href={run.source_url}
              ugc
              className={`truncate text-right text-sm ${TEXT_LINK}`}
            >
              {safeHostname(run.source_url)}
            </OutboundLink>
          ) : (
            <span className="text-right text-sm text-neutral-200">
              {ASSIST_SOURCE_KIND_LABELS[run.source_kind]}
            </span>
          )}
        </DetailRow>

        {run.source_posted_at && (
          <DetailRow label="Posted" value={formatDate(run.source_posted_at)} />
        )}

        {run.search_area?.kind === "circle" && (
          <>
            <DetailRow label="Search center" align="center" wrapLabel>
              <CoordinateValue lat={run.search_area.lat} lng={run.search_area.lng} compact />
            </DetailRow>
            <DetailRow
              label="Search radius"
              value={formatDistance(run.search_area.radius_m)}
            />
          </>
        )}

        {run.search_area?.kind === "polygon" && (
          <DetailRow
            label="Search area"
            value={`Polygon (${polygonCorners} corners)`}
          />
        )}

        {run.target_lat !== null &&
          run.target_lat !== undefined &&
          run.target_lng !== null &&
          run.target_lng !== undefined && (
            <DetailRow label="Target location" align="center" wrapLabel>
              <CoordinateValue lat={run.target_lat} lng={run.target_lng} compact />
            </DetailRow>
          )}

        {run.context && (
          <div className="space-y-1 px-4 py-3">
            <span className="block text-sm text-neutral-500">Context</span>
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-200 [overflow-wrap:anywhere]">
              {run.context}
            </p>
          </div>
        )}
      </DetailCard>
    </section>
  );
}
