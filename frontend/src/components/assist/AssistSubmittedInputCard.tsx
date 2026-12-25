"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";

import { CoordinateValue } from "@/components/records/CoordinateActions";
import { LocationCard } from "@/components/records/LocationCard";
import { Card } from "@/components/ui/Card";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { TEXT_LINK } from "@/components/ui/styles";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import {
  ASSIST_MODE_LABELS,
  ASSIST_SOURCE_KIND_LABELS,
  formatClip,
  type AssistRunRead,
} from "@/lib/assist";
import { formatDate, formatDistance } from "@/lib/format";
import { sourceHref } from "@/lib/routes";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const MEDIA_TILE = "overflow-hidden rounded-lg border border-neutral-700";

/**
 * Source card on `/assist/[id]`, displaying only the submitted source media (one tile each),
 * link or Vidit source reference, source publication date, and the selected clips of the video.
 */
export function AssistRunSourceCard({
  run,
  wide = true,
  title = "Source",
}: {
  run: AssistRunRead;
  wide?: boolean;
  title?: string;
}) {
  const [viewing, setViewing] = useState<string | null>(null);
  const media = run.source_media ?? [];
  const several = media.length > 1;
  const separateLinks = media.some((file) => file.source_url);

  const leadMedia =
    media.length > 0 ? (
      <div className={several ? "grid grid-cols-2 gap-2" : undefined}>
        {media.map((item, index) => {
          const name = several ? `Source media ${index + 1}` : "Source media";
          return item.kind === "video" ? (
            <div key={item.url} className={`${MEDIA_TILE} bg-neutral-950`}>
              <VideoPlayer
                src={item.url}
                source={{ src: item.url, filename: `assist-${run.id}-source.mp4` }}
                title="Source video"
                compact
                className="aspect-video w-full"
              />
            </div>
          ) : (
            <button
              key={item.url}
              type="button"
              aria-label={`View ${name.toLowerCase()}`}
              onClick={() => setViewing(item.url)}
              className={`${MEDIA_TILE} block w-full cursor-zoom-in bg-neutral-900`}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={item.url} alt={name} className="aspect-video w-full object-cover" />
            </button>
          );
        })}
      </div>
    ) : run.thumbnail_url ? (
      <div className={`${MEDIA_TILE} bg-neutral-900`}>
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
      <SectionEyebrow title={title} />
      <DetailCard label={title} leadBeside={wide} lead={leadMedia}>
        {separateLinks ? media.map((file, index) => {
          const link = file.source_url ?? run.source_url;
          return (
            <DetailRow key={file.url} label={`Source ${index + 1}`}>
              <SourceLabel url={link ?? null} variant="link" className="text-right text-sm" />
            </DetailRow>
          );
        }) : <DetailRow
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
        </DetailRow>}

        {run.source_posted_at && (
          <DetailRow label="Posted" value={formatDate(run.source_posted_at)} />
        )}
        {!!run.clip_ranges?.length && (
          <DetailRow label="Clips" align="start">
            <ul className="text-right text-sm tabular-nums text-neutral-200">
              {run.clip_ranges.map((clip) => (
                <li key={clip.start_s}>{formatClip(clip)}</li>
              ))}
            </ul>
          </DetailRow>
        )}
        {!run.clip_ranges?.length && run.result_summary?.analyzed_clip && (
          <DetailRow label="Analyzed clip" value={formatClip(run.result_summary.analyzed_clip)} />
        )}
      </DetailCard>
      {viewing && (
        <MediaLightbox
          source={{ src: viewing, kind: "image" }}
          alt="Source media"
          onClose={() => setViewing(null)}
        />
      )}
    </section>
  );
}

/**
 * Optional geographic constraint card shown in the side column when a search area or target
 * location was provided and no final matched location map is displayed yet.
 */
export function AssistRunConstraintCard({
  run,
  areaTitle = "Search area",
  targetTitle = "Target location",
}: {
  run: AssistRunRead;
  areaTitle?: string;
  targetTitle?: string;
}) {
  if (run.search_area?.kind === "circle") {
    return (
      <section>
        <SectionEyebrow title={areaTitle} />
        <LocationCard
          label={areaTitle}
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
        <SectionEyebrow title={areaTitle} />
        <DetailCard label={areaTitle}>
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
        <SectionEyebrow title={targetTitle} />
        <LocationCard
          label={targetTitle}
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

/** User-submitted context notes displayed in the submitted-input rail. */
export function AssistRunContextCard({ context }: { context: string | null | undefined }) {
  if (!context) return null;
  return (
    <section aria-label="Submitted context">
      <SectionEyebrow title="Submitted context" />
      <Card dense>
        <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
          {context}
        </p>
      </Card>
    </section>
  );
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

export function AssistRunCandidates({ run }: { run: AssistRunRead }) {
  const candidates = run.result_summary?.candidates ?? [];
  if (!candidates.length) return null;

  // Older providers list places considered without saying whether they were ruled out.
  const groups = [
    { title: "Ruled out", items: candidates.filter((c) => c.status === "ruled_out" || (c.status == null && c.reason)) },
    {
      title: run.has_unverified_location ? "Unverified location" : "Candidates considered",
      items: candidates.filter((c) => c.status !== "ruled_out" && (c.status != null || !c.reason)),
    },
    {
      title: "Proposed landmarks",
      items: run.outcome === "none"
        ? (run.result_summary?.landmarks ?? []).map((point) => ({ ...point, status: null, reason: null }))
        : [],
    },
  ];
  return groups.filter(({ items }) => items.length > 0).map(({ title, items }) => (
    <section key={title}>
      <SectionEyebrow title={title} />
      <DetailCard label={title}>
        {items.map((candidate, index) => (
          <div
            key={`${candidate.lat}-${candidate.lng}-${index}`}
            className="space-y-1 px-4 py-3 wrap-break-word"
          >
            <DetailRow
              compact
              label={
                <span className="text-sm font-medium text-neutral-200">
                  {candidate.label || `Candidate ${index + 1}`}
                </span>
              }
              align="center"
              wrapLabel
            >
              <CoordinateValue lat={candidate.lat} lng={candidate.lng} compact />
            </DetailRow>
            {candidate.reason && (
              <p className="text-sm leading-relaxed text-neutral-400">{candidate.reason}</p>
            )}
          </div>
        ))}
      </DetailCard>
    </section>
  ));
}
