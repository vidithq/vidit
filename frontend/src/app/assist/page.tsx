"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { AssistConfirmDialog } from "@/components/assist/AssistConfirmDialog";
import { AssistLocationCard, assistModeOf } from "@/components/assist/AssistLocationCard";
import { AssistRail } from "@/components/assist/AssistRail";
import { AssistSourceCard } from "@/components/assist/AssistSourceCard";
import {
  ASSIST_TOUR_STEPS,
  AssistWalkthroughCard,
  type AssistTourTarget,
} from "@/components/assist/AssistWalkthrough";
import { assistInput, emptyAssistSource, inspect, type AssistSourceValue } from "@/components/assist/assistMedia";
import { useDrawHistory, type ZoneShape } from "@/components/sites/ZoneEditor";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CountBadge } from "@/components/ui/CountBadge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Textarea } from "@/components/ui/Input";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { apiFetch } from "@/lib/api";
import {
  ASSIST_CONTEXT_MAX_LEN,
  ASSIST_RADIUS_DEFAULT_M,
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  assistErrorMessage,
  assistQuotaRemaining,
  assistRunDisplayTitle,
  assistRunPreview,
  assistRunPath,
  assistRunsPath,
  createAssistRun,
  mergePostTextWithContext,
  type AssistRunCreate,
  type AssistRunListItem,
  type AssistRunRead,
  type AssistSearchArea,
} from "@/lib/assist";
import { cleanNumber, coordinatePair, inBounds, pairInputs } from "@/lib/coordinates";
import { cn } from "@/lib/cn";
import { missingSummary } from "@/lib/eventMeta";
import { assistRunHref } from "@/lib/routes";
import { markAssistTourSeen, useAssistTourSeen } from "@/lib/tutorialPreference";
import {
  EMPTY_DRAW,
  drawFromZone,
  drawReady,
  zoneFromVertices,
} from "@/lib/siteZone";

const PREFILL_ZOOM = 12;

function clampRadius(raw: string | null): number {
  const n = raw ? cleanNumber(raw) : null;
  if (n === null || !Number.isFinite(n)) return ASSIST_RADIUS_DEFAULT_M;
  const clamped = Math.min(ASSIST_RADIUS_MAX_M, Math.max(ASSIST_RADIUS_MIN_M, n));
  return Math.round(clamped / 250) * 250;
}

export default function AssistPage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <AssistWorkspace />
    </Suspense>
  );
}

function AssistWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, loading: authLoading } = useRequireAuth();
  const { config, enabled, loading: configLoading, refresh: refreshConfig } = useAssistConfig();
  const userId = user?.id ?? null;

  useEffect(() => {
    if (userId) {
      refreshConfig();
    }
  }, [userId, refreshConfig]);

  // Mirror: `bot.compose_assist_shots_reply` links here with `mode`, `source_url`, `lat`, `lng` and `note`.
  const prefillLat = cleanNumber(searchParams.get("lat") ?? "");
  const prefillLng = cleanNumber(searchParams.get("lng") ?? "");
  const prefillPair =
    prefillLat !== null && prefillLng !== null && inBounds(prefillLat, prefillLng)
      ? pairInputs({ lat: prefillLat, lng: prefillLng })
      : null;
  const prefillNote = (searchParams.get("note") ?? "").trim().slice(0, ASSIST_CONTEXT_MAX_LEN);
  const fromRunId = searchParams.get("from_run")?.trim() || null;
  const tourRequested = searchParams.get("tour") === "1";

  const [source, setSource] = useState<AssistSourceValue>(() =>
    emptyAssistSource(searchParams.get("source_url") ?? ""),
  );
  const [context, setContext] = useState(prefillNote);
  const [shape, setShape] = useState<ZoneShape>(
    searchParams.get("mode") === "prove" ? "point" : "circle",
  );
  const [lat, setLat] = useState(prefillPair?.lat ?? "");
  const [lng, setLng] = useState(prefillPair?.lng ?? "");
  const [radiusM, setRadiusM] = useState(() => clampRadius(searchParams.get("radius_m")));
  const [retryRadiusM, setRetryRadiusM] = useState(ASSIST_RADIUS_DEFAULT_M);
  const mode = assistModeOf(shape);
  const drawHistory = useDrawHistory(EMPTY_DRAW);
  const drawChangeRef = useRef(drawHistory.change);
  useEffect(() => {
    drawChangeRef.current = drawHistory.change;
  }, [drawHistory.change]);

  const [busy, setBusy] = useState(false);
  const [locationOpen, setLocationOpen] = useState(!!fromRunId || !!prefillPair || shape === "point");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const tourSeen = useAssistTourSeen(userId);
  const [tourStep, setTourStep] = useState<number | null>(null);
  const [tourDismissed, setTourDismissed] = useState(false);
  const sourceSectionRef = useRef<HTMLDivElement>(null);
  const contextSectionRef = useRef<HTMLDivElement>(null);
  const locationSectionRef = useRef<HTMLDivElement>(null);

  const hydratedFromRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (!fromRunId || !enabled || hydratedFromRunRef.current === fromRunId) return;
    const controller = new AbortController();
    apiFetch<AssistRunRead>(assistRunPath(fromRunId), { signal: controller.signal })
      .then((prev) => {
        if (controller.signal.aborted) return;
        hydratedFromRunRef.current = fromRunId;
        if (prev.context) setContext(prev.context);

        setSource({
          ...emptyAssistSource(prev.source_url ?? ""),
          reusedRun: {
            runId: prev.id,
            label: assistRunDisplayTitle(prev),
            preview: assistRunPreview(prev),
            mediaCount: prev.source_media?.length ?? 0,
          },
        });

        const leadArea = prev.outcome === "area" ? prev.result_summary?.area : null;
        const circle =
          prev.mode === "prove"
            ? null
            : (leadArea ?? (prev.search_area?.kind === "circle" ? prev.search_area : null));
        if (prev.mode === "prove") {
          setShape("point");
          if (typeof prev.target_lat === "number" && typeof prev.target_lng === "number") {
            const pair = pairInputs({ lat: prev.target_lat, lng: prev.target_lng });
            setLat(pair.lat);
            setLng(pair.lng);
          }
        } else if (circle) {
          const pair = pairInputs({ lat: circle.lat, lng: circle.lng });
          setShape("circle");
          setLat(pair.lat);
          setLng(pair.lng);
          // A provider can return an off-step radius or one outside the new search slider.
          setRetryRadiusM(circle.radius_m);
          setRadiusM(circle.radius_m);
        } else if (prev.search_area?.kind === "polygon") {
          const rings = prev.search_area.coordinates.map((ring) =>
            ring
              .filter((pos) => pos.length >= 2)
              .map((pos): [number, number] => [pos[0], pos[1]]),
          );
          setShape("polygon");
          drawChangeRef.current(
            drawFromZone({
              type: "Polygon",
              coordinates: rings,
            }),
          );
        }
      })
      .catch(() => {
        // Ignore prefill errors; the analyst can still fill the form directly.
      });
    return () => controller.abort();
  }, [fromRunId, enabled]);

  const { data: recentRuns, loading: recentRunsLoading } = useApiResource<AssistRunListItem[]>(
    user && enabled ? assistRunsPath({ author: user.username, limit: 5 }) : null,
  );

  // Open the walkthrough automatically on an analyst's first blank visit, or whenever launched via `?tour=1`.
  const autoOpenTour =
    tourStep === null &&
    !tourDismissed &&
    (tourRequested ||
      (!tourSeen &&
        !recentRunsLoading &&
        recentRuns !== null &&
        recentRuns.length === 0 &&
        !fromRunId &&
        !prefillPair &&
        !searchParams.get("source_url")));
  const activeTourStep = tourStep ?? (autoOpenTour ? 0 : null);
  const activeTourTarget: AssistTourTarget | null =
    activeTourStep !== null ? ASSIST_TOUR_STEPS[activeTourStep].target : null;

  useEffect(() => {
    if (activeTourTarget === "source") {
      sourceSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (activeTourTarget === "context") {
      contextSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (activeTourTarget === "location") {
      locationSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    }
  }, [activeTourTarget]);

  function goToTourStep(next: number) {
    const clamped = Math.max(0, Math.min(ASSIST_TOUR_STEPS.length - 1, next));
    if (ASSIST_TOUR_STEPS[clamped].target === "location") {
      setLocationOpen(true);
    }
    setTourStep(clamped);
  }

  function dismissTour() {
    setTourStep(null);
    setTourDismissed(true);
    if (userId) markAssistTourSeen(userId);
    if (tourRequested) router.replace("/assist", { scroll: false });
  }

  const sectionSpotlight = (target: AssistTourTarget) => {
    if (activeTourTarget === null) return "";
    return activeTourTarget === target
      ? "rounded-lg ring-2 ring-orange-500 ring-offset-4 ring-offset-neutral-950 transition-opacity"
      : "opacity-35 transition-opacity";
  };

  const submitMutation = useMutation(
    async (payload: AssistRunCreate) => createAssistRun(payload),
    {
      onError: assistErrorMessage,
      fallback: "Could not start the geolocation assist run.",
      onSuccess: (created) => {
        setConfirmOpen(false);
        refreshConfig();
        router.push(assistRunHref(created.id));
      },
    },
  );

  if (authLoading || !user || configLoading) {
    return <PageLoading />;
  }

  if (!enabled) {
    return (
      <PageShell title="Assist">
        <EmptyState>
          Geolocation assist is not configured on this Vidit instance.
        </EmptyState>
      </PageShell>
    );
  }

  const quota = config?.quota ?? null;
  const remaining = assistQuotaRemaining(quota, mode);
  const budgetExhausted = quota?.budget_exhausted === true;
  const dailyQuotaExhausted = !user.is_admin && quota !== null && remaining === 0;

  const { missing: mediaMissing } = inspect(source);
  const sourceReady = !busy && !mediaMissing;

  const pair = coordinatePair(lat, lng);
  const hasAreaInput =
    shape === "polygon"
      ? drawHistory.state.vertices.length > 0
      : lat.trim().length > 0 || lng.trim().length > 0;
  const locationValid =
    shape === "point"
      ? pair !== null
      : !hasAreaInput || (shape === "circle" ? pair !== null : drawReady(drawHistory.state));

  const quotaAllowsStart = !budgetExhausted && !dailyQuotaExhausted;
  const canStart =
    sourceReady && locationValid && quotaAllowsStart;

  function buildPayload(): AssistRunCreate | null {
    if (!sourceReady || !locationValid) return null;

    let searchArea: AssistSearchArea | null = null;
    if (shape === "circle" && pair) {
      searchArea = { kind: "circle", lat: pair.lat, lng: pair.lng, radius_m: radiusM };
    } else if (shape === "polygon" && hasAreaInput) {
      const zone = zoneFromVertices(drawHistory.state.vertices);
      searchArea = { kind: "polygon", coordinates: zone.coordinates };
    }

    return {
      mode,
      ...assistInput(source),
      title: null,
      context: context.trim() || null,
      search_area: searchArea,
      target: shape === "point" ? pair : null,
    };
  }

  const startLabel = mode === "geolocate" ? "Start geolocation" : "Build proof";

  const missing: { key: string; label: string }[] = [];
  if (mediaMissing) {
    missing.push({ key: "media", label: mediaMissing });
  }
  if (!locationValid) {
    missing.push({
      key: "location",
      label:
        shape === "point"
          ? "Target location"
          : shape === "polygon"
            ? "Closed search polygon"
            : "Search center",
    });
  }
  if (budgetExhausted) {
    missing.push({ key: "budget", label: "Monthly capacity reached" });
  } else if (dailyQuotaExhausted) {
    missing.push({ key: "quota", label: "Daily quota reached" });
  }

  return (
    <PageShell
      column="wide"
      title="Assist"
      guideHref="/guide/assist"
      guideLabel="Assist guide"
      stickyActions={
        <div
          className={cn(
            activeTourTarget === "start" &&
              "rounded-lg ring-2 ring-orange-500/60 ring-offset-2 ring-offset-neutral-950",
          )}
        >
          <CountBadge count={missing.length} label={missingSummary(missing)}>
            {(describedBy) => (
              <Button
                action="assist"
                variant="primary"
                disabled={!canStart}
                aria-describedby={describedBy}
                onClick={() => {
                  submitMutation.reset();
                  setConfirmOpen(true);
                }}
              >
                {startLabel}
              </Button>
            )}
          </CountBadge>
        </div>
      }
      rail={
        <AssistRail
          quota={quota}
          runs={recentRuns}
          runsLoading={recentRunsLoading}
        />
      }
      narrowRail="below"
      railLabel="Quota and recent runs"
    >
      {activeTourStep !== null && activeTourTarget === "start" && (
        <AssistWalkthroughCard
          step={activeTourStep}
          pointer="top-right"
          onPrev={() => goToTourStep(activeTourStep - 1)}
          onNext={() => goToTourStep(activeTourStep + 1)}
          onDismiss={dismissTour}
        />
      )}

      <div ref={sourceSectionRef} className="space-y-3">
        <div className={sectionSpotlight("source")}>
          <AssistSourceCard
            value={source}
            onBusy={setBusy}
            reviewOpen={confirmOpen}
            onChange={setSource}
            onPostTextExtracted={(postText) => {
              setContext((prev) => mergePostTextWithContext(prev, postText, prefillNote));
            }}
          />
        </div>
        {activeTourStep !== null && activeTourTarget === "source" && (
          <AssistWalkthroughCard
            step={activeTourStep}
            onPrev={() => goToTourStep(activeTourStep - 1)}
            onNext={() => goToTourStep(activeTourStep + 1)}
            onDismiss={dismissTour}
          />
        )}
      </div>

      <div ref={contextSectionRef} className="space-y-3">
        <section className={sectionSpotlight("context")}>
          <SectionEyebrow title="Context" />
          <Card dense>
            <Textarea
              aria-label="Context notes"
              rows={3}
              maxLength={ASSIST_CONTEXT_MAX_LEN}
              value={context}
              onChange={(e) => setContext(e.target.value)}
              placeholder="Optional notes (date, unit, direction, rough location)"
            />
          </Card>
        </section>
        {activeTourStep !== null && activeTourTarget === "context" && (
          <AssistWalkthroughCard
            step={activeTourStep}
            onPrev={() => goToTourStep(activeTourStep - 1)}
            onNext={() => goToTourStep(activeTourStep + 1)}
            onDismiss={dismissTour}
          />
        )}
      </div>

      <div ref={locationSectionRef} className="space-y-3">
        <div className={sectionSpotlight("location")}>
          {!locationOpen ? (
            <SectionEyebrow title="Location" toggle={{ open: false, onToggle: () => setLocationOpen(true) }} />
          ) : (
            <AssistLocationCard
              shape={shape}
              onShapeChange={setShape}
              lat={lat}
              setLat={setLat}
              lng={lng}
              setLng={setLng}
              retryRadiusM={retryRadiusM}
              radiusM={radiusM}
              setRadiusM={setRadiusM}
              drawHistory={drawHistory}
              center={
                prefillLat !== null && prefillLng !== null && prefillPair
                  ? { lat: prefillLat, lng: prefillLng, zoom: PREFILL_ZOOM }
                  : undefined
              }
            />
          )}
        </div>
        {activeTourStep !== null && activeTourTarget === "location" && (
          <AssistWalkthroughCard
            step={activeTourStep}
            onPrev={() => goToTourStep(activeTourStep - 1)}
            onNext={() => goToTourStep(activeTourStep + 1)}
            onDismiss={dismissTour}
          />
        )}
      </div>

      {confirmOpen && (
        <AssistConfirmDialog
          source={source}
          mode={mode}
          remaining={remaining}
          submitting={submitMutation.loading}
          error={submitMutation.error}
          onClose={() => setConfirmOpen(false)}
          onConfirm={() => {
            const payload = buildPayload();
            if (!payload) {
              submitMutation.setError("Complete the required fields before starting a run.");
              return;
            }
            void submitMutation.run(payload);
          }}
        />
      )}
    </PageShell>
  );
}
