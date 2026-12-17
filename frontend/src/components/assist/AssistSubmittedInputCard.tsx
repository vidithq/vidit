"use client";

import dynamic from "next/dynamic";
import Link from "next/link";

import { LocationCard } from "@/components/records/LocationCard";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { TEXT_LINK } from "@/components/ui/styles";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import {
  ASSIST_MODE_LABELS,
  ASSIST_SOURCE_KIND_LABELS,
  type AssistRunRead,
} from "@/lib/assist";
import { formatDate, formatDistance } from "@/lib/format";
import { sourceHref } from "@/lib/routes";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

/**
 * Source card on `/assist/[id]`, displaying only the submitted source media, link or Vidit
 * source reference, and source publication date.
 */
export function AssistRunSourceCard({
  run,
  wide = true,
}: {
  run: AssistRunRead;
  wide?: boolean;
}) {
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
        <DetailRow
          label={
            run.source_kind === "source" && run.source_id
              ? "Record"
              : run.source_url
                ? "Link"
                : "Origin"
          }
        >
          {run.source_kind === "source" && run.source_id ? (
            <Link
              href={sourceHref(run.source_id)}
              className={`text-right text-sm ${TEXT_LINK}`}
            >
              Vidit source
            </Link>
          ) : run.source_url ? (
            <SourceLabel url={run.source_url} variant="link" className="text-right text-sm" />
          ) : (
            <span className="text-right text-sm text-neutral-200">
              {ASSIST_SOURCE_KIND_LABELS[run.source_kind]}
            </span>
          )}
        </DetailRow>

        {run.source_posted_at && (
          <DetailRow label="Posted" value={formatDate(run.source_posted_at)} />
        )}
      </DetailCard>
    </section>
  );
}

/**
 * Optional geographic constraint card shown in the side column when a search area or target
 * location was provided and no final matched location map is displayed yet.
 */
export function AssistRunConstraintCard({ run }: { run: AssistRunRead }) {
  if (run.search_area?.kind === "circle") {
    return (
      <section>
        <SectionEyebrow title="Search area" />
        <LocationCard
          label="Search area"
          map={
            <PointMap
              point={{ lat: run.search_area.lat, lng: run.search_area.lng }}
              radiusM={run.search_area.radius_m}
              pinPreview={false}
            />
          }
          coords={{ lat: run.search_area.lat, lng: run.search_area.lng }}
          rows={
            <DetailRow label="Radius" value={formatDistance(run.search_area.radius_m)} />
          }
        />
      </section>
    );
  }

  if (run.search_area?.kind === "polygon") {
    const polygonCorners = Math.max(0, (run.search_area.coordinates[0]?.length ?? 1) - 1);
    return (
      <section>
        <SectionEyebrow title="Search area" />
        <DetailCard label="Search area">
          <DetailRow label="Boundary" value={`Polygon (${polygonCorners} corners)`} />
        </DetailCard>
      </section>
    );
  }

  if (
    run.target_lat !== null &&
    run.target_lat !== undefined &&
    run.target_lng !== null &&
    run.target_lng !== undefined
  ) {
    return (
      <section>
        <SectionEyebrow title="Target location" />
        <LocationCard
          label="Target location"
          map={
            <PointMap
              point={{ lat: run.target_lat, lng: run.target_lng }}
              pinPreview={false}
            />
          }
          coords={{ lat: run.target_lat, lng: run.target_lng }}
        />
      </section>
    );
  }

  return null;
}

/**
 * Side-column run metadata card (`Details`), mirroring event detail pages: mode, submission
 * time, optional duration, and analyst context.
 */
export function AssistRunDetailsCard({
  run,
  durationLabel,
}: {
  run: AssistRunRead;
  durationLabel?: string | null;
}) {
  return (
    <section>
      <SectionEyebrow title="Details" />
      <DetailCard label="Details">
        <DetailRow label="Mode" value={ASSIST_MODE_LABELS[run.mode]} />
        <DetailRow label="Submitted" value={formatDate(run.created_at)} />
        {durationLabel && <DetailRow label="Duration" value={durationLabel} />}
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
