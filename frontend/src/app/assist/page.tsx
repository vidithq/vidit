"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { AssistConfirmDialog } from "@/components/assist/AssistConfirmDialog";
import { AssistLocationCard, assistModeOf } from "@/components/assist/AssistLocationCard";
import { AssistRail } from "@/components/assist/AssistRail";
import {
  AssistSourceCard,
  assistShotsPending,
  assistSourceKind,
  emptyAssistSource,
  type AssistSourceValue,
} from "@/components/assist/AssistSourceCard";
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
  buildSelectedClipRanges,
  createAssistRun,
  parseViditSourceId,
  type AssistRunCreate,
  type AssistRunListItem,
  type AssistRunRead,
  type AssistSearchArea,
} from "@/lib/assist";
import { cleanNumber, coordinatePair, inBounds, pairInputs } from "@/lib/coordinates";
import { missingSummary } from "@/lib/eventMeta";
import { parseHttp } from "@/lib/format";
import { assistRunHref } from "@/lib/routes";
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

  // Mirror: `bot.compose_assist_shots_reply` links here with `mode`, `source_url`, `lat` and `lng`.
  const prefillLat = cleanNumber(searchParams.get("lat") ?? "");
  const prefillLng = cleanNumber(searchParams.get("lng") ?? "");
  const prefillPair =
    prefillLat !== null && prefillLng !== null && inBounds(prefillLat, prefillLng)
      ? pairInputs({ lat: prefillLat, lng: prefillLng })
      : null;
  const prefillSourceId = parseViditSourceId(searchParams.get("source_id") ?? "");
  const fromRunId = searchParams.get("from_run")?.trim() || null;

  const [source, setSource] = useState<AssistSourceValue>(() =>
    emptyAssistSource(prefillSourceId ?? searchParams.get("source_url") ?? ""),
  );
  const [autoLookupSourceId, setAutoLookupSourceId] = useState<string | null>(prefillSourceId);
  const [context, setContext] = useState("");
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

  const [confirmOpen, setConfirmOpen] = useState(false);

  const hydratedFromRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (!fromRunId || !enabled || hydratedFromRunRef.current === fromRunId) return;
    const controller = new AbortController();
    apiFetch<AssistRunRead>(assistRunPath(fromRunId), { signal: controller.signal })
      .then((prev) => {
        if (controller.signal.aborted) return;
        hydratedFromRunRef.current = fromRunId;
        if (prev.context) setContext(prev.context);

        if (prev.source_id) {
          setSource(emptyAssistSource(prev.source_id));
          setAutoLookupSourceId(prev.source_id);
        } else {
          const kind = prev.source_kind === "upload" ? "upload" : "link";
          setSource({
            ...emptyAssistSource(prev.source_url ?? ""),
            postedAt: kind === "link" ? (prev.source_posted_at ?? null) : null,
            reusedRun: {
              runId: prev.id,
              kind,
              label: assistRunDisplayTitle(prev),
              preview: assistRunPreview(prev),
              mediaCount: prev.source_media?.length ?? 0,
            },
          });
        }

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

  const sourceKind = assistSourceKind(source);
  const hasMedia = source.media.length > 0 || source.reusedRun !== null;
  const sourceLinkValid = parseHttp(source.link.trim()) !== null;
  const sourceReady =
    source.matchedSource !== null || (hasMedia && (sourceKind === "link" || sourceLinkValid));

  const pair = coordinatePair(lat, lng);
  const hasAreaInput =
    shape === "polygon"
      ? drawHistory.state.vertices.length > 0
      : lat.trim().length > 0 || lng.trim().length > 0;
  const locationValid =
    shape === "point"
      ? pair !== null
      : !hasAreaInput || (shape === "circle" ? pair !== null : drawReady(drawHistory.state));

  const shotsPending = assistShotsPending(source);
  const quotaAllowsStart = !budgetExhausted && !dailyQuotaExhausted;
  const canStart =
    sourceReady && !shotsPending && locationValid && quotaAllowsStart;

  function buildPayload(): AssistRunCreate | null {
    if (!sourceReady || !locationValid) return null;

    let searchArea: AssistSearchArea | null = null;
    if (shape === "circle" && pair) {
      searchArea = { kind: "circle", lat: pair.lat, lng: pair.lng, radius_m: radiusM };
    } else if (shape === "polygon" && hasAreaInput) {
      const zone = zoneFromVertices(drawHistory.state.vertices);
      searchArea = { kind: "polygon", coordinates: zone.coordinates };
    }

    const uploadIds = source.media.map((entry) => entry.upload.id);
    const uploadId = uploadIds[0] ?? null;
    const clipRanges =
      source.shotSelection !== null
        ? buildSelectedClipRanges(source.shotSelection.shots, source.shotSelection.selectedIndices)
        : null;

    return {
      mode,
      source_kind: sourceKind,
      source_url: sourceKind === "source" ? null : source.link.trim() || null,
      source_posted_at: sourceKind === "link" ? source.postedAt : null,
      upload_id: uploadId,
      additional_upload_ids: uploadIds.slice(1),
      source_id: source.matchedSource?.id ?? null,
      retry_from_run_id: uploadId === null ? (source.reusedRun?.runId ?? null) : null,
      title: null,
      context: context.trim() || null,
      search_area: searchArea,
      target: shape === "point" ? pair : null,
      clip_ranges: clipRanges,
    };
  }

  const startLabel = mode === "geolocate" ? "Start geolocation" : "Build proof";

  const missing: { key: string; label: string }[] = [];
  if (source.matchedSource === null && !hasMedia) {
    missing.push({ key: "media", label: "Source media" });
  } else if (!sourceReady) {
    missing.push({ key: "source_url", label: "Source link" });
  }
  if (shotsPending) {
    missing.push({ key: "shots", label: "Shot detection" });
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
      stickyActions={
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
      }
      rail={
        <AssistRail
          quota={quota}
          runs={recentRuns}
          runsLoading={recentRunsLoading}
        />
      }
      railLabel="Quota and recent runs"
    >
      <AssistSourceCard
        value={source}
        onChange={setSource}
        autoLookupSourceId={autoLookupSourceId}
        onPostTextExtracted={(postText) => {
          setContext((prev) => (prev.trim() ? prev : postText.slice(0, ASSIST_CONTEXT_MAX_LEN)));
        }}
      />

      <section>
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

      {confirmOpen && (
        <AssistConfirmDialog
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
