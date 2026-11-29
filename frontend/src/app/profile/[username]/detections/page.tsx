"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { DETECTION_EMPTY } from "@/components/detections/detectionItem";
import {
  ReviewQueueRail,
  ReviewQueueSheetBar,
  type ReviewQueueProps,
} from "@/components/detections/ReviewQueueRail";
import { useTaxonomy } from "@/hooks/useTaxonomy";
import { EventEditForm } from "@/components/event-form/edit/EventEditForm";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { useApiResource } from "@/hooks/useApiResource";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import {
  detectionsReviewPath,
  type DetectionReadiness,
  type PaginatedEventDetails,
} from "@/lib/eventMeta";
import { batchCompletionBlockers } from "@/lib/events";
import { detectionsQueueHref, profileHref } from "@/lib/routes";

export default function DetectionsPage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <DetectionsReviewWorkspace />
    </Suspense>
  );
}

/**
 * The detections review workspace: opens the active detection directly in the edit form beside
 * a persistent sticky right queue rail on `lg+`, and a compact bar with a bottom sheet below `lg`.
 * `?id=<event_id>` selects a detection and stays synced via `router.replace`.
 */
function DetectionsReviewWorkspace() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, loading: authLoading } = useRequireAuth();
  const username = typeof params.username === "string" ? params.username : "";
  const isOwn = !!user && user.username === username;
  const backHref = profileHref(username);

  const [readiness, setReadiness] = useState<DetectionReadiness>("all");
  const [removedIds, setRemovedIds] = useState<Set<string>>(() => new Set());
  const urlId = searchParams.get("id");
  const [selectedId, setSelectedId] = useState<string | null>(urlId);
  const [lastUrlId, setLastUrlId] = useState<string | null>(urlId);
  if (urlId !== lastUrlId) {
    setLastUrlId(urlId);
    setSelectedId(urlId);
  }

  // The endpoint scopes to `current_user` and ignores the URL username: send a non-owner to their own profile.
  useEffect(() => {
    if (user && !isOwn) router.replace(profileHref(username));
  }, [user, isOwn, username, router]);

  const taxonomy = useTaxonomy(isOwn);
  const queuePath = isOwn ? detectionsReviewPath(readiness) : null;
  const {
    data: queueData,
    error: queueError,
    loading: queueLoading,
    refetch: refetchQueue,
  } = useApiResource<PaginatedEventDetails>(queuePath);

  // Keep the previous page painted while a readiness switch loads so the workspace does not flash.
  const [cachedQueue, setCachedQueue] = useState<{
    path: string | null;
    data: PaginatedEventDetails;
  } | null>(null);
  if (queueData !== null && cachedQueue?.path !== queuePath) {
    setCachedQueue({ path: queuePath, data: queueData });
  }
  const activeQueue = queueData ?? cachedQueue?.data ?? null;

  const rawItems = activeQueue?.items ?? [];
  const visibleItems = rawItems.filter((item) => !removedIds.has(item.id));
  const stillInServer = rawItems.filter((item) => removedIds.has(item.id));
  const removedReady = stillInServer.filter(
    (item) => batchCompletionBlockers(item).length === 0,
  ).length;
  const removedIncomplete = stillInServer.length - removedReady;
  const readyTotal = Math.max(0, (activeQueue?.ready_total ?? 0) - removedReady);
  const incompleteTotal = Math.max(0, (activeQueue?.incomplete_total ?? 0) - removedIncomplete);
  const filteredTotal = Math.max(0, (activeQueue?.total ?? 0) - stillInServer.length);

  const matchedIndex =
    selectedId !== null ? visibleItems.findIndex((item) => item.id === selectedId) : -1;
  const currentIndex = matchedIndex >= 0 ? matchedIndex : visibleItems.length > 0 ? 0 : -1;
  const current = currentIndex >= 0 ? visibleItems[currentIndex] : null;

  const selectDetection = useCallback(
    (id: string) => {
      setSelectedId(id);
      router.replace(detectionsQueueHref(username, id), { scroll: false });
    },
    [router, username],
  );

  // Sync the URL to the resolved selection when `?id=` is omitted or points outside the active set.
  useEffect(() => {
    if (!isOwn || queueLoading || !current) return;
    if (urlId !== current.id) {
      router.replace(detectionsQueueHref(username, current.id), { scroll: false });
    }
  }, [isOwn, queueLoading, current, urlId, router, username]);

  const handleDone = useCallback(() => {
    if (!current) return;
    const next = visibleItems[currentIndex + 1] ?? visibleItems[currentIndex - 1] ?? null;
    setRemovedIds((prev) => {
      const copy = new Set(prev);
      copy.add(current.id);
      return copy;
    });
    setSelectedId(next ? next.id : null);
    router.replace(detectionsQueueHref(username, next?.id), { scroll: false });
    refetchQueue();
  }, [current, visibleItems, currentIndex, router, username, refetchQueue]);

  if (authLoading || !user || !isOwn) {
    return <PageLoading />;
  }

  if (queueError && !activeQueue) {
    return (
      <PageShell back backFallback={backHref} title="Detections">
        <ErrorNotice error={queueError} onRetry={refetchQueue} />
      </PageShell>
    );
  }

  if (!activeQueue) {
    return <PageLoading />;
  }

  if (readyTotal + incompleteTotal === 0) {
    return (
      <PageShell back backFallback={backHref} title="Detections">
        <EmptyState variant="boxed">{DETECTION_EMPTY.all}</EmptyState>
      </PageShell>
    );
  }

  const hasPrevious = currentIndex > 0;
  const hasNext = currentIndex >= 0 && currentIndex < visibleItems.length - 1;
  const position =
    current !== null
      ? `Detection ${currentIndex + 1} of ${Math.max(filteredTotal, visibleItems.length)}`
      : null;

  const queueProps: ReviewQueueProps = {
    items: visibleItems,
    currentId: current?.id ?? null,
    position,
    readiness,
    onReadinessChange: setReadiness,
    readyTotal,
    incompleteTotal,
    loading: queueLoading,
    hasPrevious,
    hasNext,
    onPrevious: () => {
      if (hasPrevious) selectDetection(visibleItems[currentIndex - 1].id);
    },
    onNext: () => {
      if (hasNext) selectDetection(visibleItems[currentIndex + 1].id);
    },
    onSelect: selectDetection,
  };

  const rail = <ReviewQueueRail {...queueProps} />;
  const phoneBar = <ReviewQueueSheetBar {...queueProps} />;

  if (!current) {
    return (
      <PageShell
        back
        backFallback={backHref}
        title="Detections"
        rail={rail}
        railLabel="Detection queue"
        narrowRail="hidden"
      >
        {phoneBar}
        <EmptyState variant="boxed">{DETECTION_EMPTY[readiness]}</EmptyState>
      </PageShell>
    );
  }

  return (
    <EventEditForm
      geo={current}
      redirectTo={backHref}
      isOwner
      taxonomy={taxonomy}
      onDone={handleDone}
      onCreditChanged={refetchQueue}
      panels={phoneBar}
      rail={rail}
      railLabel="Detection queue"
      narrowRail="hidden"
    />
  );
}
