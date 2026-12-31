"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { AssistConfirmDialog } from "@/components/assist/AssistConfirmDialog";
import { AssistLocationCard, assistModeOf } from "@/components/assist/AssistLocationCard";
import { AssistRail } from "@/components/assist/AssistRail";
import { AssistSourceCard } from "@/components/assist/AssistSourceCard";
import {
  assistInput,
  emptyAssistSource,
  inspect,
  normalizeClipRanges,
  type AssistSourceValue,
} from "@/components/assist/assistMedia";
import type { Range } from "@/components/assist/ClipEditor";
import { useDrawHistory, type ZoneShape } from "@/components/sites/ZoneEditor";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CountBadge } from "@/components/ui/CountBadge";
import { EmptyState } from "@/components/ui/EmptyState";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Textarea } from "@/components/ui/Input";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  WALKTHROUGH_DIM_CLASS,
  WalkthroughCard,
  walkthroughSpotlightClass,
  type WalkthroughStep,
} from "@/components/ui/Walkthrough";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { useWalkthrough } from "@/hooks/useWalkthrough";
import { apiFetch } from "@/lib/api";
import { ASSIST_MAX_LATITUDE } from "@/lib/api-constants";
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
import { useHelpHidden } from "@/lib/helpPreference";
import { assistRunHref, GUIDE_ROUTES } from "@/lib/routes";
import {
  EMPTY_DRAW,
  drawFromZone,
  drawReady,
  zoneFromVertices,
} from "@/lib/siteZone";

const PREFILL_ZOOM = 12;

type AssistTourTarget = "source" | "context" | "location" | "start";
type AssistShotsTourTarget = "shots" | "clips";

const ASSIST_OUTCOMES = [
  { label: "Place found", tone: "accent" as const, note: "Matched pin, proof figure, and Create draft." },
  { label: "Search lead", tone: "neutral" as const, note: "Suggested search area and candidate notes." },
  { label: "Multiple locations", tone: "warning" as const, note: "Separate scenes or files to rerun individually." },
  { label: "Not found / No match", tone: "neutral" as const, note: "Ruled-out candidates and retry options." },
];

const ASSIST_TOUR_STEPS: readonly WalkthroughStep<AssistTourTarget>[] = [
  {
    target: "source",
    title: "Source",
    body: "Paste a link from an X, public Telegram, TikTok, or Facebook post and click Import. Use Add source to bring in additional posts.",
  },
  {
    target: "context",
    title: "Context",
    body: "Add rough region, date, camera direction, or landmarks (up to 3,000 characters). Post text from a link fills in automatically.",
  },
  {
    target: "location",
    title: "Location",
    body: "Draw a Polygon or Radius to guide a Geolocate run, or switch to Target location to drop a point and build a proof.",
  },
  {
    target: "start",
    title: "Start geolocation",
    body: "Runs are public as soon as they start. The outcome badge and next actions appear at the top of the run page once finished.",
    extra: (
      <div className="grid gap-2 sm:grid-cols-3">
        {ASSIST_OUTCOMES.map(({ label, tone, note }) => (
          <div
            key={label}
            className="space-y-1 rounded-md border border-neutral-700 bg-neutral-900 p-2.5"
          >
            <Pill tone={tone}>{label}</Pill>
            <p className="text-xs leading-relaxed text-neutral-400">{note}</p>
          </div>
        ))}
      </div>
    ),
  },
];

const ASSIST_TOUR_TARGETS = ASSIST_TOUR_STEPS.map((s) => s.target);

const ASSIST_SHOTS_STEPS: readonly WalkthroughStep<AssistShotsTourTarget>[] = [
  {
    target: "shots",
    title: "Select shots",
    body: "Click or drag across the detected cuts showing the scene to geolocate. Focusing on one continuous scene produces better matches.",
  },
  {
    target: "clips",
    title: "Edit clips and capture frames",
    body: "Open Edit clips to set exact timestamps, or capture a sharp video frame to include alongside the clip.",
  },
];

const ASSIST_SHOTS_TARGETS = ASSIST_SHOTS_STEPS.map((s) => s.target);

function clampRadius(raw: string | null): number {
  const n = raw ? cleanNumber(raw) : null;
  if (n === null || !Number.isFinite(n)) return ASSIST_RADIUS_DEFAULT_M;
  const clamped = Math.min(ASSIST_RADIUS_MAX_M, Math.max(ASSIST_RADIUS_MIN_M, n));
  return Math.round(clamped / 250) * 250;
}

function retryFingerprint(input: {
  reusedRunId: string | null;
  mediaIndex: number | null;
  additionalUploadIds: string[];
  ranges: Range[];
  context: string;
  shape: ZoneShape;
  lat: string;
  lng: string;
  radiusM: number;
  polygon: readonly [number, number][];
}): string {
  return JSON.stringify({
    reusedRunId: input.reusedRunId,
    mediaIndex: input.mediaIndex,
    additionalUploadIds: input.additionalUploadIds,
    ranges: input.ranges,
    context: input.context.trim(),
    shape: input.shape,
    lat: input.lat.trim(),
    lng: input.lng.trim(),
    radiusM: input.shape === "circle" ? input.radiusM : null,
    polygon: input.shape === "polygon" ? input.polygon : [],
  });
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
  const rawMediaIndex = searchParams.get("media_index");
  const parsedMediaIndex =
    rawMediaIndex !== null && rawMediaIndex.trim() !== "" ? Number(rawMediaIndex) : NaN;
  const prefillMediaIndex =
    Number.isInteger(parsedMediaIndex) && parsedMediaIndex >= 0 ? parsedMediaIndex : null;
  const prefillClipStart = cleanNumber(searchParams.get("clip_start") ?? "");
  const prefillClipEnd = cleanNumber(searchParams.get("clip_end") ?? "");
  const prefillClip: Range | null =
    prefillClipStart !== null &&
    prefillClipEnd !== null &&
    Number.isFinite(prefillClipStart) &&
    Number.isFinite(prefillClipEnd) &&
    prefillClipStart >= 0 &&
    prefillClipEnd > prefillClipStart
      ? [prefillClipStart, prefillClipEnd]
      : null;
  const clearArea = searchParams.get("clear_area") === "1";
  const explicitProve = searchParams.get("mode") === "prove" && prefillPair !== null;
  const tourRequested = searchParams.get("tour") === "1";

  const [source, setSource] = useState<AssistSourceValue>(() =>
    emptyAssistSource(searchParams.get("source_url") ?? ""),
  );
  const [context, setContext] = useState(prefillNote);
  const [retryBaseline, setRetryBaseline] = useState<string | null>(null);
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
  const initialFormRef = useRef({ shape, lat, lng, radiusM, prefillNote });
  useEffect(() => {
    initialFormRef.current = { shape, lat, lng, radiusM, prefillNote };
  }, [shape, lat, lng, radiusM, prefillNote]);

  const [busy, setBusy] = useState(false);
  const [locationOpen, setLocationOpen] = useState(!!fromRunId || !!prefillPair || shape === "point");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const sourceSectionRef = useRef<HTMLDivElement>(null);
  const contextSectionRef = useRef<HTMLDivElement>(null);
  const locationSectionRef = useRef<HTMLDivElement>(null);

  const hydratedFromRunRef = useRef<string | null>(null);
  const prefillClipStartVal = prefillClip?.[0] ?? null;
  const prefillClipEndVal = prefillClip?.[1] ?? null;
  useEffect(() => {
    if (!fromRunId || !enabled || hydratedFromRunRef.current === fromRunId) return;
    const controller = new AbortController();
    apiFetch<AssistRunRead>(assistRunPath(fromRunId), { signal: controller.signal })
      .then((prev) => {
        if (controller.signal.aborted) return;
        hydratedFromRunRef.current = fromRunId;
        const init = initialFormRef.current;
        const nextContext = prev.context ?? init.prefillNote;
        if (prev.context) setContext(prev.context);

        const summary = prev.result_summary;
        const selectedMedia =
          prefillMediaIndex !== null && prev.source_media?.[prefillMediaIndex]
            ? prev.source_media[prefillMediaIndex]
            : null;
        const resolvedMediaIndex = selectedMedia ? prefillMediaIndex : null;
        const videoUrl = selectedMedia
          ? selectedMedia.kind === "video"
            ? selectedMedia.url
            : null
          : (prev.source_media?.find((m) => m.kind === "video")?.url ?? null);
        const nextRanges: Range[] = !videoUrl
          ? []
          : prefillClipStartVal !== null && prefillClipEndVal !== null
            ? [[prefillClipStartVal, prefillClipEndVal]]
            : prev.clip_ranges?.length
              ? prev.clip_ranges.map((c): Range => [c.start_s, c.end_s])
              : summary?.analyzed_clip
                ? [[summary.analyzed_clip.start_s, summary.analyzed_clip.end_s]]
                : [];

        setSource({
          ...emptyAssistSource(prev.source_url ?? ""),
          reusedRun: {
            runId: prev.id,
            label: assistRunDisplayTitle(prev),
            preview: selectedMedia
              ? selectedMedia.kind === "video"
                ? { storage_url: selectedMedia.url, kind: "video", role: "source" }
                : {
                    storage_url: selectedMedia.url,
                    kind: "image",
                    role: "source",
                    hasDerivatives: false,
                  }
              : assistRunPreview(prev),
            mediaCount: selectedMedia ? 1 : (prev.source_media?.length ?? 0),
            mediaIndex: resolvedMediaIndex,
            sourceUrl: selectedMedia?.source_url ?? prev.source_url ?? null,
            videoUrl,
            duration: 0,
            ranges: nextRanges,
            status: videoUrl ? "loading" : "ready",
            shots: [],
          },
        });

        let nextShape: ZoneShape = init.shape;
        let nextLat = init.lat;
        let nextLng = init.lng;
        let nextRadiusM = init.radiusM;
        let nextPolygon: [number, number][] = [];

        if (explicitProve) {
          nextShape = "point";
          setShape("point");
        } else if (clearArea) {
          nextShape = "circle";
          nextLat = "";
          nextLng = "";
          nextRadiusM = ASSIST_RADIUS_DEFAULT_M;
          setShape("circle");
          setLat("");
          setLng("");
          setRadiusM(ASSIST_RADIUS_DEFAULT_M);
        } else {
          const leadArea = prev.outcome === "area" ? prev.result_summary?.area : null;
          const circle =
            prev.mode === "prove"
              ? null
              : (leadArea ?? (prev.search_area?.kind === "circle" ? prev.search_area : null));
          if (prev.mode === "prove") {
            nextShape = "point";
            setShape("point");
            if (typeof prev.target_lat === "number" && typeof prev.target_lng === "number") {
              const pair = pairInputs({ lat: prev.target_lat, lng: prev.target_lng });
              nextLat = pair.lat;
              nextLng = pair.lng;
              setLat(pair.lat);
              setLng(pair.lng);
            }
          } else if (circle) {
            const pair = pairInputs({ lat: circle.lat, lng: circle.lng });
            nextShape = "circle";
            nextLat = pair.lat;
            nextLng = pair.lng;
            nextRadiusM = circle.radius_m;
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
            const nextDraw = drawFromZone({
              type: "Polygon",
              coordinates: rings,
            });
            nextShape = "polygon";
            nextPolygon = nextDraw.vertices;
            setShape("polygon");
            drawChangeRef.current(nextDraw);
          }
        }

        const isMultipleShotRelaunch =
          prev.outcome === "multiple_locations" &&
          (prefillClipStartVal !== null || resolvedMediaIndex !== null);
        if (
          prev.status === "succeeded" &&
          !isMultipleShotRelaunch &&
          (prev.outcome === "area" ||
            prev.outcome === "multiple_locations" ||
            prev.outcome === "none")
        ) {
          setRetryBaseline(
            retryFingerprint({
              reusedRunId: prev.id,
              mediaIndex: resolvedMediaIndex,
              additionalUploadIds: [],
              ranges: nextRanges,
              context: nextContext,
              shape: nextShape,
              lat: nextLat,
              lng: nextLng,
              radiusM: nextRadiusM,
              polygon: nextPolygon,
            }),
          );
        } else {
          setRetryBaseline(null);
        }
      })
      .catch(() => {
        // Ignore prefill errors; the analyst can still fill the form directly.
      });
    return () => controller.abort();
  }, [
    fromRunId,
    enabled,
    prefillMediaIndex,
    prefillClipStartVal,
    prefillClipEndVal,
    clearArea,
    explicitProve,
  ]);

  const { data: recentRuns, loading: recentRunsLoading } = useApiResource<AssistRunListItem[]>(
    user && enabled ? assistRunsPath({ author: user.username, limit: 5 }) : null,
  );

  const helpHidden = useHelpHidden();

  const tour = useWalkthrough({
    tourId: "assist",
    userId,
    targets: ASSIST_TOUR_TARGETS,
    autoOpen: false,
    requested: tourRequested,
    onTargetEnter: (target) => {
      if (target === "location") setLocationOpen(true);
    },
    onClearRequest: () => router.replace("/assist", { scroll: false }),
  });

  const hasMultiShotVideo =
    source.items.some(
      (item) => item.kind === "video" && item.status === "ready" && item.shots.length > 1,
    ) ||
    (source.reusedRun?.status === "ready" && source.reusedRun.shots.length > 1);
  const shotsTour = useWalkthrough({
    tourId: "assist-shots",
    userId: user?.id ?? null,
    targets: ASSIST_SHOTS_TARGETS,
    autoOpen:
      !!user &&
      !authLoading &&
      !configLoading &&
      enabled &&
      !helpHidden &&
      hasMultiShotVideo &&
      tour.activeStep === null,
    requested: false,
  });

  const spotlightTarget: AssistTourTarget | null =
    tour.activeTarget ?? (shotsTour.activeStep !== null ? "source" : null);

  useEffect(() => {
    if (spotlightTarget === "source") {
      sourceSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    } else if (spotlightTarget === "context") {
      contextSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    } else if (spotlightTarget === "location") {
      locationSectionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    }
  }, [spotlightTarget]);

  const submitMutation = useMutation(
    async (payload: AssistRunCreate) => createAssistRun(payload),
    {
      onError: assistErrorMessage,
      fallback: "Could not start the geolocation assist run.",
      onSuccess: ({ run, reused }) => {
        setConfirmOpen(false);
        refreshConfig();
        router.push(
          assistRunHref(run.id, {
            reused,
            relatedRunId: reused ? null : (run.related_run?.id ?? null),
            relatedDiffs: reused ? undefined : run.related_run?.differences,
          }),
        );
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

  const { missing: mediaMissing, video: activeVideo } = inspect(source);
  const sourceReady = !busy && !mediaMissing;

  const pair = coordinatePair(lat, lng);
  const hasAreaInput =
    shape === "polygon"
      ? drawHistory.state.vertices.length > 0
      : lat.trim().length > 0 || lng.trim().length > 0;
  const latitudeOutOfRange =
    shape === "polygon"
      ? drawHistory.state.vertices.some(([, latVal]) => Math.abs(latVal) > ASSIST_MAX_LATITUDE)
      : pair !== null && Math.abs(pair.lat) > ASSIST_MAX_LATITUDE;
  const locationValid =
    !latitudeOutOfRange &&
    (shape === "point"
      ? pair !== null
      : !hasAreaInput || (shape === "circle" ? pair !== null : drawReady(drawHistory.state)));

  const activeRanges = source.reusedRun?.videoUrl
    ? normalizeClipRanges(source.reusedRun.ranges, source.reusedRun.duration)
    : activeVideo
      ? normalizeClipRanges(activeVideo.ranges, activeVideo.duration)
      : [];
  const currentFingerprint = retryFingerprint({
    reusedRunId: source.reusedRun?.runId ?? null,
    mediaIndex: source.reusedRun?.mediaIndex ?? null,
    additionalUploadIds: source.items.map((item) => item.id),
    ranges: activeRanges,
    context,
    shape,
    lat,
    lng,
    radiusM,
    polygon: drawHistory.state.vertices,
  });
  const unchangedFromRetry = retryBaseline !== null && currentFingerprint === retryBaseline;

  const quotaAllowsStart = !budgetExhausted && !dailyQuotaExhausted;
  const canStart =
    sourceReady && locationValid && quotaAllowsStart && !unchangedFromRetry;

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
      label: latitudeOutOfRange
        ? `Latitude between -${ASSIST_MAX_LATITUDE}° and ${ASSIST_MAX_LATITUDE}°`
        : shape === "point"
          ? "Target location"
          : shape === "polygon"
            ? "Closed search polygon"
            : "Search center",
    });
  }
  if (unchangedFromRetry) {
    missing.push({ key: "unchanged", label: "Change clip, source, context, or location" });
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
      guideHref={GUIDE_ROUTES.assist}
      guideLabel="Assist guide"
      stickyActions={
        <div className={walkthroughSpotlightClass(spotlightTarget, "start")}>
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
        <div className={cn(spotlightTarget !== null && WALKTHROUGH_DIM_CLASS)}>
          <AssistRail
            quota={quota}
            runs={recentRuns}
            runsLoading={recentRunsLoading}
          />
        </div>
      }
      narrowRail="below"
      railLabel="Quota and recent runs"
    >
      <div ref={sourceSectionRef} className={walkthroughSpotlightClass(spotlightTarget, "source")}>
        <AssistSourceCard
          value={source}
          onBusy={setBusy}
          reviewOpen={confirmOpen}
          onChange={(next) => {
            if (!next.reusedRun) setRetryBaseline(null);
            setSource(next);
          }}
          onPostTextExtracted={(postText) => {
            setContext((prev) => mergePostTextWithContext(prev, postText, prefillNote));
          }}
        />
      </div>

      <div ref={contextSectionRef} className={walkthroughSpotlightClass(spotlightTarget, "context")}>
        <section>
          <SectionEyebrow title="Context" concept="assist_context" />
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
      </div>

      <div ref={locationSectionRef} className={walkthroughSpotlightClass(spotlightTarget, "location")}>
        {!locationOpen ? (
          <SectionEyebrow
            title="Location"
            concept="assist_location"
            toggle={{ open: false, onToggle: () => setLocationOpen(true) }}
          />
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
        {latitudeOutOfRange && (
          <FieldError alert>
            Latitude must be between -{ASSIST_MAX_LATITUDE}° and {ASSIST_MAX_LATITUDE}°.
          </FieldError>
        )}
      </div>

      {tour.activeStep !== null && (
        <WalkthroughCard
          steps={ASSIST_TOUR_STEPS}
          step={tour.activeStep}
          label="Assist walkthrough"
          guideHref={GUIDE_ROUTES.assist}
          guideLabel="Read the full Assist guide"
          onPrev={tour.prev}
          onNext={tour.next}
          onDismiss={tour.dismiss}
        />
      )}

      {tour.activeStep === null && shotsTour.activeStep !== null && (
        <WalkthroughCard
          steps={ASSIST_SHOTS_STEPS}
          step={shotsTour.activeStep}
          label="Video shots walkthrough"
          guideHref={GUIDE_ROUTES.assist}
          guideLabel="Read the Assist guide"
          onPrev={shotsTour.prev}
          onNext={shotsTour.next}
          onDismiss={shotsTour.dismiss}
        />
      )}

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
