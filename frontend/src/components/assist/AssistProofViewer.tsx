"use client";

import dynamic from "next/dynamic";
import { Expand } from "lucide-react";

import { AssistStepsLog } from "@/components/assist/AssistStepsLog";
import { AssistSubmittedInputCard } from "@/components/assist/AssistSubmittedInputCard";
import { CoordinateValue } from "@/components/records/CoordinateActions";
import { LocationCard } from "@/components/records/LocationCard";
import { Button } from "@/components/ui/Button";
import { CARD_FRAME, Card } from "@/components/ui/Card";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { MediaDownloadButton } from "@/components/ui/MediaDownloadButton";
import { PageColumns } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { FLOATING_CONTROL, HOVER_REVEAL } from "@/components/ui/styles";
import type { AssistRunRead } from "@/lib/assist";
import { cn } from "@/lib/cn";
import { formatDistance } from "@/lib/format";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

function formatConfidence(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return trimmed[0].toUpperCase() + trimmed.slice(1).toLowerCase();
}

/**
 * Proof-first presentation for a succeeded `place` assist run: proof figure, proof summary,
 * submitted input, and collapsible analysis log in the main column; matched location map and
 * landmarks in the side column.
 */
export function AssistProofViewer({
  run,
  durationLabel,
  onOpenLightbox,
}: {
  run: AssistRunRead;
  durationLabel: string | null;
  onOpenLightbox: () => void;
}) {
  const summary = run.result_summary ?? null;
  const location = summary?.location ?? null;
  const camera = summary?.camera ?? null;
  const landmarks = summary?.landmarks ?? [];
  const metrics = run.metrics ?? null;

  return (
    <PageColumns
      stickySide
      main={
        <>
          {run.proof_image_url && (
            <section>
              <SectionEyebrow title="Proof figure" />
              <div className={cn(CARD_FRAME, "group relative overflow-hidden bg-neutral-950")}>
                <button
                  type="button"
                  onClick={onOpenLightbox}
                  aria-label="Open proof figure full size"
                  className="block w-full cursor-zoom-in p-3"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={run.proof_image_url}
                    alt="Geolocation proof figure"
                    className="max-h-[38rem] w-full object-contain"
                  />
                </button>
                <div
                  className={`absolute top-2 right-2 z-10 flex items-center gap-1 ${HOVER_REVEAL}`}
                >
                  <MediaDownloadButton
                    source={{
                      src: run.proof_image_url,
                      filename: `assist-${run.id}-proof.png`,
                    }}
                  />
                  <Button
                    icon
                    variant="ghost"
                    aria-label="Expand proof figure"
                    title="Expand proof figure"
                    onClick={onOpenLightbox}
                    className={FLOATING_CONTROL}
                  >
                    <Expand size={16} />
                  </Button>
                </div>
              </div>
            </section>
          )}

          {(summary?.proof_text || summary?.text) && (
            <section>
              <SectionEyebrow title="Proof summary" />
              <Card dense>
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                  {summary.proof_text ?? summary.text}
                </p>
              </Card>
            </section>
          )}

          <AssistSubmittedInputCard run={run} wide />

          <AssistStepsLog run={run} collapsible defaultOpen={false} />
        </>
      }
      side={
        <>
          {location && (
            <section>
              <SectionEyebrow title="Location" />
              <LocationCard
                label="Matched location"
                map={<PointMap point={{ lat: location.lat, lng: location.lng }} pinPreview={false} />}
                coords={{ lat: location.lat, lng: location.lng }}
                rows={
                  <>
                    {location.radius_m !== null && location.radius_m !== undefined && (
                      <DetailRow label="Radius" value={formatDistance(location.radius_m)} />
                    )}
                    {location.confidence && (
                      <DetailRow label="Confidence" value={formatConfidence(location.confidence)} />
                    )}
                    {camera && (
                      <DetailRow label="Camera" align="center" wrapLabel>
                        <CoordinateValue lat={camera.lat} lng={camera.lng} compact />
                      </DetailRow>
                    )}
                    {metrics?.camera_heading_deg !== null &&
                      metrics?.camera_heading_deg !== undefined && (
                        <DetailRow
                          label="Camera heading"
                          value={`${Math.round(metrics.camera_heading_deg)}°`}
                        />
                      )}
                    {durationLabel && <DetailRow label="Duration" value={durationLabel} />}
                  </>
                }
              />
            </section>
          )}

          {landmarks.length > 0 && (
            <section>
              <SectionEyebrow title={`Landmarks (${landmarks.length})`} />
              <DetailCard label="Landmarks">
                {landmarks.map((landmark, index) => (
                  <DetailRow
                    key={`${landmark.lat}-${landmark.lng}-${index}`}
                    label={landmark.label || `Landmark ${index + 1}`}
                    align="center"
                    wrapLabel
                  >
                    <CoordinateValue lat={landmark.lat} lng={landmark.lng} compact />
                  </DetailRow>
                ))}
              </DetailCard>
            </section>
          )}
        </>
      }
    />
  );
}
