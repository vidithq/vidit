"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { useTakedown } from "@/components/admin/useTakedown";
import { AssistProofViewer } from "@/components/assist/AssistProofViewer";
import { AssistSearchNotesCard } from "@/components/assist/AssistSearchNotesCard";
import { AssistStepsLog } from "@/components/assist/AssistStepsLog";
import {
  AssistRunConstraintCard,
  AssistRunDetailsCard,
  AssistRunSourceCard,
} from "@/components/assist/AssistSubmittedInputCard";
import { DraftPill, RecordSubtitle } from "@/components/records/RecordBadges";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { Tooltip } from "@/components/ui/Tooltip";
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
import {
  assistHref,
  assistRunHref,
  eventEditHref,
  GUIDE_ROUTES,
  submitHref,
} from "@/lib/routes";
import type { Conflict, Tag } from "@/types";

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

function relatedRunKindLabel(run: AssistRunRead): string {
  if (isAssistRunActive(run.status)) return "run already in progress";
  if (run.outcome === "place") return "verified run";
  if (run.outcome === "area") return "search area run";
  if (run.outcome === "multiple_locations") return "multi-location run";
  return "earlier run";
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
  const { refresh: refreshConfig, enabled: assistEnabled } = useAssistConfig();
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
  const isAuthor = user !== null && user.username === run.author.username;
  const canContinue = user !== null && assistEnabled;
  const activeClip = run.clip_ranges?.[0] ?? summary?.analyzed_clip ?? null;
  const activeRelated =
    !reused && relatedId !== null && relatedId !== runId && relatedRun !== null
      ? relatedRun
      : null;
  const relatedIsActive = activeRelated ? isAssistRunActive(activeRelated.status) : false;
  const relatedIsFinished = activeRelated !== null && activeRelated.status === "succeeded";
  const relatedIsOwn =
    activeRelated !== null && user !== null && user.username === activeRelated.author.username;

  const retryHref = assistHref({ fromRun: run.id });
  const continueHref = assistHref({
    fromRun: run.id,
    clipStart: activeClip?.start_s,
    clipEnd: activeClip?.end_s,
  });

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

      {run.status === "succeeded" &&
        (run.outcome === "area" ||
          run.outcome === "multiple_locations" ||
          run.outcome === "none") && (
        <>
          {isAuthor && canRetryProof && (
            <Button
              action="retry"
              variant="primary"
              disabled={proofMutation.loading}
              onClick={() => void proofMutation.run()}
            >
              {proofMutation.loading ? "Starting…" : "Retry proof only"}
            </Button>
          )}
          {canContinue && (
            <Tooltip
              label={
                run.mode === "prove"
                  ? "Open Assist prefilled to adjust the target coordinates."
                  : "Open Assist prefilled with this media to change clip, context, or search area."
              }
            >
              <Link href={continueHref} className={buttonClasses("secondary")}>
                <ActionIcon action="retry" />
                {run.mode === "prove" ? "Adjust target" : "Adjust & rerun"}
              </Link>
            </Tooltip>
          )}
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

  const submittedInputRail = (
    <>
      <AssistRunSourceCard run={run} wide={false} title="Submitted input" />
      <AssistRunDetailsCard run={run} durationLabel={durationLabel} />
      <AssistRunConstraintCard run={run} />
    </>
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
              <Tooltip label={badge.hint}>
                <Pill tone={badge.tone}>{badge.label}</Pill>
              </Tooltip>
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
      {activeRelated && (relatedIsActive || relatedIsFinished) && (
        <Callout role="status">
          {relatedDiffs.length > 0
            ? relatedIsOwn
              ? `This run uses ${relatedDiffPhrase} from your ${relatedRunKindLabel(activeRelated)} on this source. `
              : `This run uses ${relatedDiffPhrase} from @${activeRelated.author.username}'s ${relatedRunKindLabel(activeRelated)} on this source. `
            : relatedIsOwn
              ? `This run repeats your ${relatedRunKindLabel(activeRelated)} on this source. `
              : `This run repeats @${activeRelated.author.username}'s ${relatedRunKindLabel(activeRelated)} on this source. `}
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
          main={<AssistStepsLog run={run} />}
          side={submittedInputRail}
        />
      )}

      {run.status === "succeeded" && run.outcome === "place" && (
        <AssistProofViewer
          run={run}
          durationLabel={durationLabel}
          onOpenLightbox={() => setProofLightboxOpen(true)}
        />
      )}

      {run.status === "succeeded" &&
        (run.outcome === "area" ||
          run.outcome === "multiple_locations" ||
          run.outcome === "none") && (
        <PageColumns
          stickySide
          main={
            <>
              <AssistSearchNotesCard run={run} canRelaunch={canContinue} />
              <AssistStepsLog run={run} collapsible defaultOpen={false} />
            </>
          }
          side={submittedInputRail}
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
              <AssistStepsLog run={run} collapsible defaultOpen />
            </>
          }
          side={submittedInputRail}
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
