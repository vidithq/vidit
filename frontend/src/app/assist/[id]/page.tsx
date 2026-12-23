"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { useTakedown } from "@/components/admin/useTakedown";
import { AssistProofViewer } from "@/components/assist/AssistProofViewer";
import { AssistStepsLog } from "@/components/assist/AssistStepsLog";
import {
  AssistRunCandidates,
  AssistRunConstraintCard,
  AssistRunDetailsCard,
  AssistRunSourceCard,
} from "@/components/assist/AssistSubmittedInputCard";
import { LocationCard } from "@/components/records/LocationCard";
import { DraftPill, RecordSubtitle } from "@/components/records/RecordBadges";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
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
  GUIDE_ROUTES,
  submitHref,
} from "@/lib/routes";
import type { Conflict, Tag } from "@/types";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const POLL_INTERVAL_MS = 4_000;
const ALLOWED_RELATED_DIFFS = new Set(["mode", "media", "clips", "search area", "target", "context"]);
const PLURAL_OR_MASS_DIFFS = new Set(["clips", "media"]);

function formatRelatedDiffPhrase(diffs: readonly string[]): string {
  if (diffs.length === 0) return "different parameters";
  if (diffs.length === 1) {
    const [only] = diffs;
    return PLURAL_OR_MASS_DIFFS.has(only) ? `different ${only}` : `a different ${only}`;
  }
  if (diffs.length === 2) return `different ${diffs[0]} and ${diffs[1]}`;
  return `different ${diffs.slice(0, -1).join(", ")}, and ${diffs[diffs.length - 1]}`;
}

export default function AssistRunPage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <AssistRunContent />
    </Suspense>
  );
}

function AssistRunContent() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const { refresh: refreshConfig } = useAssistConfig();
  const runId = typeof params.id === "string" ? params.id : "";
  const reused = searchParams.get("reused") === "1";
  const relatedId = searchParams.get("related")?.trim() || null;
  const relatedDiffs = (searchParams.get("diff") ?? "")
    .split(",")
    .map((part) => part.trim())
    .filter((part) => ALLOWED_RELATED_DIFFS.has(part));
  const relatedDiffPhrase = formatRelatedDiffPhrase(relatedDiffs);

  const {
    data: run,
    error,
    refetch,
  } = useApiResource<AssistRunRead>(runId ? assistRunPath(runId) : null);
  const { data: relatedRun } = useApiResource<AssistRunRead>(
    !reused && relatedId && relatedId !== runId ? assistRunPath(relatedId) : null,
  );

  const report = useReportContent("assist_run", runId);
  const takedown = useTakedown({
    kind: "assist_run",
    id: runId,
    withheld: run?.hidden_at != null,
    onChanged: refetch,
  });

  const [nowMs, setNowMs] = useState(() => Date.now());
  const retryUntil = Date.parse(run?.result_summary?.proof_retry_until ?? "");
  const canRetryProof = run?.outcome === "none" && retryUntil > nowMs;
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
    if (!active && !canRetryProof) return;
    const tick = setTimeout(() => setNowMs(Date.now()), active ? 1000 : retryUntil - nowMs);
    return () => clearTimeout(tick);
  }, [active, canRetryProof, retryUntil, nowMs]);

  const proofMutation = useMutation(
    () => apiFetch<AssistRunRead>(`${assistRunPath(runId)}/retry-proof`, { method: "POST" }),
    {
      onError: assistErrorMessage,
      fallback: "Could not retry the visual proof.",
      onSuccess: ({ id }) => {
        refreshConfig();
        router.push(assistRunHref(id));
      },
    },
  );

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

  const badge = assistStatusBadge(run.status, run.outcome, run.mode, run.has_unverified_location);
  const title = assistRunDisplayTitle(run);
  const startedAtMs = new Date(run.started_at ?? run.created_at).getTime();
  const liveElapsedS =
    active && Number.isFinite(startedAtMs)
      ? Math.max(0, (nowMs - startedAtMs) / 1000)
      : null;
  const durationLabel = formatAssistDuration(run.duration_s ?? liveElapsedS);

  const summary = run.result_summary ?? null;
  const area = run.mode === "geolocate" && run.outcome === "area" ? summary?.area : null;
  const isAuthor = user !== null && user.username === run.author.username;
  const activeRelated =
    !reused && relatedId !== null && relatedId !== runId && relatedRun !== null
      ? relatedRun
      : null;
  const relatedIsActive = activeRelated ? isAssistRunActive(activeRelated.status) : false;
  const relatedIsPlace =
    activeRelated !== null &&
    activeRelated.status === "succeeded" &&
    activeRelated.outcome === "place";
  const relatedIsOwn =
    activeRelated !== null && user !== null && user.username === activeRelated.author.username;

  const retryHref = assistHref({ fromRun: run.id });

  const actionError =
    proofMutation.error ??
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
        <>
          {canRetryProof && (
            <Button
              action="retry"
              variant="primary"
              disabled={proofMutation.loading}
              onClick={() => void proofMutation.run()}
            >
              {proofMutation.loading ? "Starting…" : "Retry proof only"}
            </Button>
          )}
          <Link href={retryHref} className={buttonClasses(canRetryProof ? "secondary" : "primary")}>
            <ActionIcon action="retry" />
            {run.mode === "prove"
              ? "Retry with adjusted target"
              : area
                ? "Retry with this area"
                : "Try again"}
          </Link>
        </>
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
      guideHref={user ? `${GUIDE_ROUTES.assist}#outcomes` : undefined}
      guideLabel="Assist outcomes guide"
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
      {reused && (active || (run.status === "succeeded" && run.outcome === "place")) && (
        <Callout role="status">
          {isAuthor
            ? active
              ? "You already have an identical run in progress. Your daily quota was not used."
              : "You already have a verified run for this input. Your daily quota was not used."
            : active
              ? `An identical run by @${run.author.username} is already in progress. Your daily quota was not used.`
              : `An identical run by @${run.author.username} already found this location. Your daily quota was not used.`}
        </Callout>
      )}
      {activeRelated && (relatedIsActive || relatedIsPlace) && (
        <Callout role="status">
          {relatedIsOwn
            ? relatedIsActive
              ? `This run uses ${relatedDiffPhrase} from your run already in progress on this source. `
              : `This run uses ${relatedDiffPhrase} from your verified run on this source. `
            : relatedIsActive
              ? `This run uses ${relatedDiffPhrase} from @${activeRelated.author.username}'s run already in progress on this source. `
              : `This run uses ${relatedDiffPhrase} from @${activeRelated.author.username}'s verified run on this source. `}
          <Link href={assistRunHref(activeRelated.id)} className={TEXT_LINK}>
            View existing run
          </Link>
        </Callout>
      )}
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
                      (area
                        ? "This area is a starting point for the search. The exact location remains unverified."
                        : run.mode === "prove"
                          ? "Could not confirm a visual match at the target location."
                          : "The available evidence could not narrow the search.")}
                  </p>
                  {summary?.next_check && (
                    <p className="text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                      <span className="font-medium text-neutral-100">Next check</span> · {summary.next_check}
                    </p>
                  )}
                </Card>
              </section>

              <AssistRunCandidates run={run} />

              <AssistRunSourceCard run={run} wide />

              <AssistStepsLog run={run} collapsible defaultOpen={false} />
            </>
          }
          side={
            <>
              {area && (
                <section>
                  <SectionEyebrow title="Suggested search area" />
                  <LocationCard
                    label="Suggested search area"
                    map={
                      <PointMap
                        point={{ lat: area.lat, lng: area.lng }}
                        radiusM={area.radius_m}
                        pinPreview={false}
                      />
                    }
                    rows={
                      <DetailRow label="Estimated radius" value={formatDistance(area.radius_m)} />
                    }
                  />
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
