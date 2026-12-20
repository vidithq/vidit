"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

import { useTakedown } from "@/components/admin/useTakedown";
import { AssistProofViewer } from "@/components/assist/AssistProofViewer";
import { AssistStepsLog } from "@/components/assist/AssistStepsLog";
import {
  AssistRunConstraintCard,
  AssistRunDetailsCard,
  AssistRunSourceCard,
} from "@/components/assist/AssistSubmittedInputCard";
import { CoordinateValue } from "@/components/records/CoordinateActions";
import { LocationCard } from "@/components/records/LocationCard";
import { DraftPill, RecordSubtitle } from "@/components/records/RecordBadges";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { WithheldBanner } from "@/components/WithheldBanner";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import {
  assistErrorMessage,
  assistRunDisplayTitle,
  assistRunPath,
  assistStatusBadge,
  cancelAssistRun,
  createAssistRunDraft,
  downloadAssistRunOsa,
  formatAssistDuration,
  handoffAssistRunToSubmit,
  isAssistRunActive,
  type AssistRunRead,
} from "@/lib/assist";
import { formatDistance } from "@/lib/format";
import {
  assistHref,
  assistRunHref,
  eventEditHref,
  submitHref,
} from "@/lib/routes";
import type { Conflict, Tag } from "@/types";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const POLL_INTERVAL_MS = 4_000;

export default function AssistRunPage() {
  const params = useParams();
  const router = useRouter();
  const { user } = useAuth();
  const { refresh: refreshConfig } = useAssistConfig();
  const runId = typeof params.id === "string" ? params.id : "";

  const {
    data: run,
    error,
    refetch,
  } = useApiResource<AssistRunRead>(runId ? assistRunPath(runId) : null);

  const report = useReportContent("assist_run", runId);
  const takedown = useTakedown({
    kind: "assist_run",
    id: runId,
    withheld: run?.hidden_at != null,
    onChanged: refetch,
  });

  const [nowMs, setNowMs] = useState<number | null>(null);
  const [proofLightboxOpen, setProofLightboxOpen] = useState(false);

  const active = run ? isAssistRunActive(run.status) : false;
  const wasActiveRef = useRef(false);

  useEffect(() => {
    if (wasActiveRef.current && !active && run) {
      refreshConfig();
    }
    wasActiveRef.current = active;
  }, [active, run, refreshConfig]);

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
      refreshConfig();
    },
  });

  const downloadMutation = useMutation(() => downloadAssistRunOsa(runId), {
    onError: assistErrorMessage,
    fallback: "Could not download the OSA archive.",
  });

  const createDraftMutation = useMutation(() => createAssistRunDraft(runId), {
    onError: assistErrorMessage,
    fallback: "Could not create a draft event from this run.",
    onSuccess: ({ event_id }) => {
      refetch();
      router.push(eventEditHref(event_id));
    },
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

  const badge = assistStatusBadge(run.status, run.outcome, run.mode);
  const title = assistRunDisplayTitle(run);
  const startedAtMs = new Date(run.started_at ?? run.created_at).getTime();
  const liveElapsedS =
    active && nowMs !== null && Number.isFinite(startedAtMs)
      ? Math.max(0, (nowMs - startedAtMs) / 1000)
      : null;
  const durationLabel = formatAssistDuration(run.duration_s ?? liveElapsedS);

  const summary = run.result_summary ?? null;
  const area = summary?.area ?? null;
  const candidates = summary?.candidates ?? [];
  const isAuthor = user !== null && user.username === run.author.username;

  const retryHref = assistHref({ fromRun: run.id });

  const actionError =
    cancelMutation.error ??
    downloadMutation.error ??
    createDraftMutation.error ??
    openSubmitMutation.error;

  const stickyActions = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <ShareControl path={assistRunHref(run.id)} />
      {takedown.control}
      {!isAuthor && report.trigger}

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
            disabled={downloadMutation.loading || createDraftMutation.loading || openSubmitMutation.loading}
            onClick={() => void downloadMutation.run()}
          >
            {downloadMutation.loading ? "Downloading…" : "Download .osa.zip"}
          </Button>
          {isAuthor && run.published_event_id ? (
            <Link href={eventEditHref(run.published_event_id)} className={buttonClasses("primary")}>
              <ActionIcon action="continue" />
              Review draft
            </Link>
          ) : isAuthor ? (
            <Button
              action="publish"
              variant="primary"
              disabled={createDraftMutation.loading || downloadMutation.loading}
              onClick={() => void createDraftMutation.run()}
            >
              {createDraftMutation.loading ? "Creating…" : "Create draft"}
            </Button>
          ) : (
            user && (
              <Button
                action="continue"
                variant="primary"
                disabled={openSubmitMutation.loading || downloadMutation.loading}
                onClick={() => void openSubmitMutation.run()}
              >
                {openSubmitMutation.loading ? "Preparing…" : "Open in Submit"}
              </Button>
            )
          )}
        </>
      )}

      {isAuthor && run.status === "succeeded" && (run.outcome === "area" || run.outcome === "none") && (
        <Link href={retryHref} className={buttonClasses("primary")}>
          <ActionIcon action="retry" />
          {run.mode === "prove" ? "Retry with adjusted target" : "Retry with narrower area"}
        </Link>
      )}

      {isAuthor && (run.status === "failed" || run.status === "cancelled") && (
        <Link href={retryHref} className={buttonClasses("secondary")}>
          <ActionIcon action="retry" />
          Try again
        </Link>
      )}
    </div>
  );

  return (
    <PageShell
      back
      backFallback="/assist"
      column="wide"
      headerSide={null}
      title={title}
      subtitle={
        <RecordSubtitle
          byline={<AuthorByline author={run.author} avatar />}
          kind="assist"
          badges={
            <>
              <Pill tone={badge.tone}>{badge.label}</Pill>
              {run.published_event_id && <DraftPill />}
            </>
          }
        />
      }
      stickyActions={stickyActions}
    >
      {run.hidden_at && <WithheldBanner since={run.hidden_at} noun="assist run" />}
      {!isAuthor && report.panel}
      <ErrorNotice error={actionError} />
      {takedown.error && <FieldError alert>{takedown.error}</FieldError>}

      {active && (
        <PageColumns
          stickySide
          main={
            <>
              <AssistStepsLog run={run} />
              <AssistRunSourceCard run={run} wide />
            </>
          }
          side={
            <>
              <AssistRunConstraintCard run={run} />
              <AssistRunDetailsCard run={run} durationLabel={durationLabel} />
            </>
          }
        />
      )}

      {run.status === "succeeded" && run.outcome === "place" && (
        <AssistProofViewer
          run={run}
          durationLabel={durationLabel}
          onOpenLightbox={() => setProofLightboxOpen(true)}
        />
      )}

      {run.status === "succeeded" && (run.outcome === "area" || run.outcome === "none") && (
        <PageColumns
          stickySide
          main={
            <>
              <section>
                <SectionEyebrow
                  title={run.mode === "prove" ? "Verification notes" : "Search notes"}
                />
                <Card dense>
                  <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                    {summary?.text ||
                      (run.outcome === "area"
                        ? "Analysis narrowed the footage to a candidate area without confirming a single point."
                        : run.mode === "prove"
                          ? "Could not confirm a visual match at the target location."
                          : "Analysis could not confirm a match in the searched area.")}
                  </p>
                </Card>
              </section>

              <AssistRunSourceCard run={run} wide />

              <AssistStepsLog run={run} collapsible defaultOpen={false} />
            </>
          }
          side={
            <>
              {area && (
                <section>
                  <SectionEyebrow title="Narrowed area" />
                  <LocationCard
                    label="Narrowed area"
                    map={
                      <PointMap
                        point={{ lat: area.lat, lng: area.lng }}
                        radiusM={area.radius_m}
                        pinPreview={false}
                      />
                    }
                    coords={{ lat: area.lat, lng: area.lng }}
                    rows={<DetailRow label="Radius" value={formatDistance(area.radius_m)} />}
                  />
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
              {!area && <AssistRunConstraintCard run={run} />}
              <AssistRunDetailsCard run={run} durationLabel={durationLabel} />
            </>
          }
        />
      )}

      {(run.status === "failed" || run.status === "cancelled") && (
        <PageColumns
          stickySide
          main={
            <>
              {run.status === "failed" && (
                <ErrorNotice
                  error={run.error_message || "This geolocation assist run failed before completion."}
                />
              )}
              <AssistRunSourceCard run={run} wide />
              <AssistStepsLog run={run} collapsible defaultOpen />
            </>
          }
          side={
            <>
              <AssistRunConstraintCard run={run} />
              <AssistRunDetailsCard run={run} durationLabel={durationLabel} />
            </>
          }
        />
      )}

      {proofLightboxOpen && run.proof_image_url && (
        <MediaLightbox
          source={{
            src: run.proof_image_url,
            kind: "image",
            filename: `assist-${run.id}-proof.png`,
          }}
          alt="Geolocation proof figure"
          onClose={() => setProofLightboxOpen(false)}
        />
      )}
    </PageShell>
  );
}
