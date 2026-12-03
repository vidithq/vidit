"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Maximize2 } from "lucide-react";

import { AssistSubmittedInputCard } from "@/components/assist/AssistSubmittedInputCard";
import { CoordinateValue } from "@/components/records/CoordinateActions";
import { LocationCard } from "@/components/records/LocationCard";
import { ShareControl } from "@/components/share/ShareControl";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { ProgressSteps } from "@/components/ui/ProgressSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { FLOATING_CONTROL, TEXT_LINK } from "@/components/ui/styles";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import {
  ASSIST_MODE_LABELS,
  ASSIST_PROGRESS_STEPS,
  assistActiveStepIndex,
  assistErrorMessage,
  assistRunDisplayTitle,
  assistRunPath,
  assistStatusBadge,
  cancelAssistRun,
  downloadAssistRunOsa,
  formatAssistDuration,
  handoffAssistRunToSubmit,
  isAssistRunActive,
  type AssistRunRead,
} from "@/lib/assist";
import { formatDate, formatDistance } from "@/lib/format";
import { assistHref, assistRunHref, profileHref, submitHref } from "@/lib/routes";
import type { Conflict, Tag } from "@/types";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const POLL_INTERVAL_MS = 4_000;

export default function AssistRunPage() {
  const params = useParams();
  const router = useRouter();
  const { user } = useAuth();
  const runId = typeof params.id === "string" ? params.id : "";

  const {
    data: run,
    error,
    refetch,
  } = useApiResource<AssistRunRead>(runId ? assistRunPath(runId) : null);

  const [nowMs, setNowMs] = useState<number | null>(null);
  const [proofLightboxOpen, setProofLightboxOpen] = useState(false);

  const active = run ? isAssistRunActive(run.status) : false;

  useEffect(() => {
    if (!active) return;
    const poll = setInterval(() => {
      refetch();
    }, POLL_INTERVAL_MS);
    return () => clearInterval(poll);
  }, [active, refetch]);

  useEffect(() => {
    if (!active) return;
    const tick = setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => clearInterval(tick);
  }, [active]);

  const cancelMutation = useMutation(() => cancelAssistRun(runId), {
    onError: assistErrorMessage,
    fallback: "Could not cancel this run.",
    onSuccess: () => {
      refetch();
    },
  });

  const downloadMutation = useMutation(() => downloadAssistRunOsa(runId), {
    onError: assistErrorMessage,
    fallback: "Could not download the OSA archive.",
  });

  const openSubmitMutation = useMutation(
    async () => {
      const [conflicts, tags] = await Promise.all([
        apiFetch<Conflict[]>("/conflicts").catch(() => [] as Conflict[]),
        apiFetch<Tag[]>("/tags").catch(() => [] as Tag[]),
      ]);
      await handoffAssistRunToSubmit(runId, { conflicts, tags });
    },
    {
      onError: assistErrorMessage,
      fallback: "Could not prepare this run for Submit.",
      onSuccess: () => {
        router.push(submitHref("single"));
      },
    },
  );

  if (error) {
    return <PageError error={error} onRetry={refetch} backHref="/assist" backLabel="Back to Assist" />;
  }

  if (!run) {
    return <PageLoading />;
  }

  const badge = assistStatusBadge(run.status, run.outcome);
  const title = assistRunDisplayTitle(run);
  const startedAtMs = new Date(run.started_at ?? run.created_at).getTime();
  const liveElapsedS =
    active && nowMs !== null && Number.isFinite(startedAtMs)
      ? Math.max(0, (nowMs - startedAtMs) / 1000)
      : null;
  const durationLabel = formatAssistDuration(run.duration_s ?? liveElapsedS);

  const summary = run.result_summary ?? null;
  const location = summary?.location ?? null;
  const camera = summary?.camera ?? null;
  const landmarks = summary?.landmarks ?? [];
  const area = summary?.area ?? null;
  const candidates = summary?.candidates ?? [];

  const circleSearch = run.search_area?.kind === "circle" ? run.search_area : null;
  const retryHref = assistHref({
    mode: run.mode,
    lat: area?.lat ?? circleSearch?.lat ?? run.target_lat ?? undefined,
    lng: area?.lng ?? circleSearch?.lng ?? run.target_lng ?? undefined,
    radiusM: area?.radius_m ?? circleSearch?.radius_m ?? undefined,
    sourceKind: run.source_kind,
    sourceUrl: run.source_url,
    sourceId: run.source_id,
  });

  const actionError =
    cancelMutation.error ?? downloadMutation.error ?? openSubmitMutation.error;

  const stickyActions = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <ShareControl path={assistRunHref(run.id)} />

      {active && run.can_cancel && (
        <ConfirmButton
          label="Cancel"
          action="cancel"
          disabled={cancelMutation.loading}
          onConfirm={() => void cancelMutation.run()}
        />
      )}

      {run.status === "succeeded" && run.outcome === "place" && run.has_osa_archive && (
        <>
          <Button
            action="export"
            variant="secondary"
            disabled={downloadMutation.loading || openSubmitMutation.loading}
            onClick={() => void downloadMutation.run()}
          >
            {downloadMutation.loading ? "Downloading…" : "Download .osa.zip"}
          </Button>
          {user && (
            <Button
              action="continue"
              variant="primary"
              disabled={openSubmitMutation.loading || downloadMutation.loading}
              onClick={() => void openSubmitMutation.run()}
            >
              {openSubmitMutation.loading ? "Preparing…" : "Open in Submit"}
            </Button>
          )}
        </>
      )}

      {run.status === "succeeded" && (run.outcome === "area" || run.outcome === "none") && (
        <>
          <Link href={retryHref} className={buttonClasses("secondary")}>
            <ActionIcon action="retry" />
            Retry with narrower area
          </Link>
          <Link href={submitHref("single", "request")} className={buttonClasses("primary")}>
            <ActionIcon action="request" />
            Post as Request
          </Link>
        </>
      )}

      {(run.status === "failed" || run.status === "cancelled") && user && (
        <Link href={retryHref} className={buttonClasses("secondary")}>
          <ActionIcon action="retry" />
          Try again
        </Link>
      )}
    </div>
  );

  const activeStep = assistActiveStepIndex(run.stage, run.status, run.progress);
  const progressSteps = ASSIST_PROGRESS_STEPS.map((label, idx) => ({
    label,
    spinner: active && idx === activeStep,
    detail: active && idx === activeStep ? (run.stage_detail ?? undefined) : undefined,
  }));

  const subtitle = (
    <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
      <span>Public</span>
      <span aria-hidden>·</span>
      <span>
        Run by{" "}
        <Link href={profileHref(run.author.username)} className={TEXT_LINK}>
          {run.author.username}
        </Link>
      </span>
      <span aria-hidden>·</span>
      <span>{ASSIST_MODE_LABELS[run.mode]}</span>
      <span aria-hidden>·</span>
      <span>{formatDate(run.created_at)}</span>
      {durationLabel && (
        <>
          <span aria-hidden>·</span>
          <span>{durationLabel}</span>
        </>
      )}
    </span>
  );

  return (
    <PageShell
      back
      backFallback="/assist"
      column="wide"
      title={
        <span className="inline-flex flex-wrap items-center gap-2">
          <span>{title}</span>
          <Pill tone={badge.tone}>{badge.label}</Pill>
        </span>
      }
      subtitle={subtitle}
      stickyActions={stickyActions}
    >
      <ErrorNotice error={actionError} />

      {active && (
        <PageColumns
          stickySide
          main={
            <Card as="section" aria-label="Progress">
              <SectionEyebrow title="Progress" margin="none" />
              <ProgressSteps steps={progressSteps} active={activeStep} />
              <p className="text-xs text-neutral-500">
                {run.status === "queued"
                  ? "Queued for analysis. This page updates automatically."
                  : durationLabel
                    ? `Elapsed: ${durationLabel}. This page updates automatically.`
                    : "Analysis in progress. This page updates automatically."}
              </p>
            </Card>
          }
          side={<AssistSubmittedInputCard run={run} />}
        />
      )}

      {run.status === "succeeded" && run.outcome === "place" && (
        <PageColumns
          stickySide
          main={
            <>
              {run.proof_image_url && (
                <section>
                  <SectionEyebrow title="Proof figure" />
                  <DetailCard label="Proof figure">
                    <div className="group relative overflow-hidden bg-neutral-950 p-3">
                      <button
                        type="button"
                        onClick={() => setProofLightboxOpen(true)}
                        aria-label="Open proof figure full size"
                        className="block w-full cursor-zoom-in overflow-hidden rounded"
                      >
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={run.proof_image_url}
                          alt="Geolocation proof figure"
                          className="max-h-[34rem] w-full object-contain"
                        />
                      </button>
                      <Button
                        icon
                        variant="ghost"
                        aria-label="Expand proof figure"
                        onClick={() => setProofLightboxOpen(true)}
                        className={`absolute top-5 right-5 ${FLOATING_CONTROL}`}
                      >
                        <Maximize2 size={16} />
                      </Button>
                    </div>
                  </DetailCard>
                </section>
              )}

              {(summary?.proof_text || summary?.text) && (
                <Card as="section" aria-label="Proof summary">
                  <SectionEyebrow title="Proof summary" margin="none" />
                  <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                    {summary.proof_text ?? summary.text}
                  </p>
                </Card>
              )}
            </>
          }
          side={
            <>
              {location && (
                <section>
                  <SectionEyebrow title="Location" />
                  <DetailCard label="Location">
                    <DetailRow label="Coordinates" align="center" wrapLabel>
                      <CoordinateValue lat={location.lat} lng={location.lng} />
                    </DetailRow>
                    {location.radius_m !== null && location.radius_m !== undefined && (
                      <DetailRow label="Radius" value={formatDistance(location.radius_m)} />
                    )}
                    {location.confidence && (
                      <DetailRow label="Confidence" value={location.confidence} />
                    )}
                    {camera && (
                      <DetailRow label="Camera" align="center" wrapLabel>
                        <CoordinateValue lat={camera.lat} lng={camera.lng} compact />
                      </DetailRow>
                    )}
                    {durationLabel && <DetailRow label="Duration" value={durationLabel} />}
                  </DetailCard>
                </section>
              )}

              {landmarks.length > 0 && (
                <section>
                  <SectionEyebrow title="Landmarks" />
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
      )}

      {run.status === "succeeded" && (run.outcome === "area" || run.outcome === "none") && (
        <PageColumns
          stickySide
          main={
            <>
              <Card as="section" aria-label="Search notes">
                <SectionEyebrow title="Search notes" margin="none" />
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                  {summary?.text ||
                    (run.outcome === "area"
                      ? "Analysis narrowed the footage to a candidate area without confirming a single point."
                      : "Analysis could not confirm a match in the searched area.")}
                </p>
              </Card>

              {area && (
                <LocationCard
                  label="Narrowed area preview"
                  map={<PointMap point={{ lat: area.lat, lng: area.lng }} />}
                  coords={{ lat: area.lat, lng: area.lng }}
                  rows={<DetailRow label="Radius" value={formatDistance(area.radius_m)} />}
                />
              )}
            </>
          }
          side={
            <>
              {area && (
                <section>
                  <SectionEyebrow title="Narrowed area" />
                  <DetailCard label="Narrowed area">
                    <DetailRow label="Center" align="center" wrapLabel>
                      <CoordinateValue lat={area.lat} lng={area.lng} compact />
                    </DetailRow>
                    <DetailRow label="Radius" value={formatDistance(area.radius_m)} />
                  </DetailCard>
                </section>
              )}

              {candidates.length > 0 && (
                <section>
                  <SectionEyebrow title="Candidates considered" />
                  <DetailCard label="Candidates considered">
                    {candidates.map((candidate, index) => (
                      <DetailRow
                        key={`${candidate.lat}-${candidate.lng}-${index}`}
                        label={candidate.label || `Candidate ${index + 1}`}
                        align="center"
                        wrapLabel
                      >
                        <CoordinateValue lat={candidate.lat} lng={candidate.lng} compact />
                      </DetailRow>
                    ))}
                  </DetailCard>
                </section>
              )}

              <AssistSubmittedInputCard run={run} />
            </>
          }
        />
      )}

      {(run.status === "failed" || run.status === "cancelled") && (
        <PageColumns
          stickySide
          main={
            run.status === "failed" ? (
              <ErrorNotice
                error={run.error_message || "This geolocation assist run failed before completion."}
              />
            ) : (
              <Card as="section" aria-label="Run cancelled">
                <SectionEyebrow title="Run cancelled" margin="none" />
                <p className="text-sm text-neutral-400">
                  This run was cancelled before it finished.
                </p>
              </Card>
            )
          }
          side={<AssistSubmittedInputCard run={run} />}
        />
      )}

      {proofLightboxOpen && run.proof_image_url && (
        <MediaLightbox
          source={{
            src: run.proof_image_url,
            kind: "image",
            filename: `assist-${run.id}-proof.jpg`,
          }}
          alt="Geolocation proof figure"
          onClose={() => setProofLightboxOpen(false)}
        />
      )}
    </PageShell>
  );
}
