"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import { AssistConfirmDialog } from "@/components/assist/AssistConfirmDialog";
import { AssistRail } from "@/components/assist/AssistRail";
import {
  AssistSearchAreaCard,
  type SearchAreaShape,
} from "@/components/assist/AssistSearchAreaCard";
import {
  AssistSourceCard,
  type AssistSourceValue,
  type AssistUiSourceKind,
} from "@/components/assist/AssistSourceCard";
import { LocationPicker } from "@/components/event-form/fields/LocationPicker";
import { useDrawHistory } from "@/components/sites/ZoneEditor";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CountBadge } from "@/components/ui/CountBadge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Textarea } from "@/components/ui/Input";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { apiFetch } from "@/lib/api";
import {
  ASSIST_CONTEXT_MAX_LEN,
  ASSIST_MODE_LABELS,
  ASSIST_RADIUS_DEFAULT_M,
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  assistErrorMessage,
  assistQuotaRemaining,
  assistRunDisplayTitle,
  assistRunPath,
  assistRunsPath,
  buildSelectedClipRanges,
  createAssistRun,
  parseViditSourceId,
  type AssistMode,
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

const MODE_OPTIONS: SegmentedControlOption<AssistMode>[] = [
  { value: "geolocate", label: ASSIST_MODE_LABELS.geolocate },
  { value: "prove", label: ASSIST_MODE_LABELS.prove },
];

function clampRadius(raw: string | number | null | undefined): number {
  const n = typeof raw === "number" ? raw : raw ? cleanNumber(raw) : null;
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
  const initialMode: AssistMode = searchParams.get("mode") === "prove" ? "prove" : "geolocate";
  const prefillLat = cleanNumber(searchParams.get("lat") ?? "");
  const prefillLng = cleanNumber(searchParams.get("lng") ?? "");
  const prefillPair =
    prefillLat !== null && prefillLng !== null && inBounds(prefillLat, prefillLng)
      ? pairInputs({ lat: prefillLat, lng: prefillLng })
      : null;
  const prefillRadius = clampRadius(searchParams.get("radius_m"));
  const rawSourceKind = searchParams.get("source_kind");
  const initialSourceKind: AssistUiSourceKind =
    rawSourceKind === "upload" ||
    rawSourceKind === "source" ||
    rawSourceKind === "link"
      ? rawSourceKind
      : "link";
  const prefillSourceUrl = searchParams.get("source_url") ?? "";
  const prefillSourceId = parseViditSourceId(searchParams.get("source_id") ?? "");
  const fromRunId = searchParams.get("from_run")?.trim() || null;

  const [mode, setMode] = useState<AssistMode>(initialMode);
  const [source, setSource] = useState<AssistSourceValue>({
    kind: initialSourceKind,
    link: {
      url: prefillSourceUrl,
      upload: null,
      postedAt: null,
      postText: null,
      mediaIndex: 0,
      mediaCount: 0,
    },
    directUpload: {
      upload: null,
      sourceUrl: initialSourceKind === "upload" ? prefillSourceUrl : "",
    },
    reusedRun: null,
    sourceInput: prefillSourceId ?? "",
    matchedSource: null,
    shotSelection: null,
  });
  const [autoLookupSourceId, setAutoLookupSourceId] = useState<string | null>(
    initialSourceKind === "source" ? prefillSourceId : null,
  );
  const [context, setContext] = useState("");
  const [areaShape, setAreaShape] = useState<SearchAreaShape>("circle");
  const [areaLat, setAreaLat] = useState(prefillPair?.lat ?? "");
  const [areaLng, setAreaLng] = useState(prefillPair?.lng ?? "");
  const [areaRadiusM, setAreaRadiusM] = useState(prefillRadius);
  const drawHistory = useDrawHistory(EMPTY_DRAW);
  const drawChangeRef = useRef(drawHistory.change);
  useEffect(() => {
    drawChangeRef.current = drawHistory.change;
  }, [drawHistory.change]);

  const [targetLat, setTargetLat] = useState(
    initialMode === "prove" ? (prefillPair?.lat ?? "") : "",
  );
  const [targetLng, setTargetLng] = useState(
    initialMode === "prove" ? (prefillPair?.lng ?? "") : "",
  );
  const [confirmOpen, setConfirmOpen] = useState(false);

  const hydratedFromRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (!fromRunId || !enabled || hydratedFromRunRef.current === fromRunId) return;
    const controller = new AbortController();
    apiFetch<AssistRunRead>(assistRunPath(fromRunId), { signal: controller.signal })
      .then((prev) => {
        if (controller.signal.aborted) return;
        hydratedFromRunRef.current = fromRunId;
        setMode(prev.mode);
        if (prev.context) setContext(prev.context);

        const reusedMedia = {
          runId: prev.id,
          label: assistRunDisplayTitle(prev),
          thumbnailUrl: prev.thumbnail_url ?? null,
        };

        if (prev.source_id) {
          setSource((cur) => ({
            ...cur,
            kind: "source",
            reusedRun: null,
            sourceInput: prev.source_id ?? "",
            matchedSource: null,
            shotSelection: null,
          }));
          setAutoLookupSourceId(prev.source_id);
        } else if (prev.source_kind === "upload") {
          setSource((cur) => ({
            ...cur,
            kind: "upload",
            reusedRun: reusedMedia,
            shotSelection: null,
            directUpload: {
              upload: null,
              sourceUrl: prev.source_url ?? "",
            },
          }));
        } else {
          setSource((cur) => ({
            ...cur,
            kind: "link",
            reusedRun: reusedMedia,
            shotSelection: null,
            link: {
              url: prev.source_url ?? "",
              upload: null,
              postedAt: prev.source_posted_at ?? null,
              postText: null,
              mediaIndex: 0,
              mediaCount: 0,
            },
          }));
        }

        if (prev.mode === "prove") {
          if (
            prev.target_lat !== null &&
            prev.target_lat !== undefined &&
            prev.target_lng !== null &&
            prev.target_lng !== undefined
          ) {
            const pair = pairInputs({ lat: prev.target_lat, lng: prev.target_lng });
            setTargetLat(pair.lat);
            setTargetLng(pair.lng);
          }
        } else {
          const leadArea = prev.result_summary?.area ?? null;
          if (leadArea) {
            const pair = pairInputs({ lat: leadArea.lat, lng: leadArea.lng });
            setAreaShape("circle");
            setAreaLat(pair.lat);
            setAreaLng(pair.lng);
            setAreaRadiusM(clampRadius(leadArea.radius_m));
          } else if (prev.search_area?.kind === "circle") {
            const pair = pairInputs({ lat: prev.search_area.lat, lng: prev.search_area.lng });
            setAreaShape("circle");
            setAreaLat(pair.lat);
            setAreaLng(pair.lng);
            setAreaRadiusM(clampRadius(prev.search_area.radius_m));
          } else if (prev.search_area?.kind === "polygon") {
            const rings = prev.search_area.coordinates.map((ring) =>
              ring
                .filter((pos) => pos.length >= 2)
                .map((pos): [number, number] => [pos[0], pos[1]]),
            );
            setAreaShape("polygon");
            drawChangeRef.current(
              drawFromZone({
                type: "Polygon",
                coordinates: rings,
              }),
            );
          }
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

  const uploadSourceUrlValid =
    parseHttp(source.directUpload.sourceUrl.trim()) !== null;
  const hasUploadMedia = source.directUpload.upload !== null || source.reusedRun !== null;

  const sourceReady =
    (source.kind === "link" && (source.link.upload !== null || source.reusedRun !== null)) ||
    (source.kind === "upload" && hasUploadMedia && uploadSourceUrlValid) ||
    (source.kind === "source" && source.matchedSource !== null);

  const areaCenter = coordinatePair(areaLat, areaLng);
  const hasAreaInput =
    areaShape === "circle"
      ? areaLat.trim().length > 0 || areaLng.trim().length > 0
      : drawHistory.state.vertices.length > 0;
  const searchAreaValid =
    mode !== "geolocate" ||
    !hasAreaInput ||
    (areaShape === "circle" ? areaCenter !== null : drawReady(drawHistory.state));

  const targetCoords = coordinatePair(targetLat, targetLng);
  const targetValid = mode !== "prove" || targetCoords !== null;

  const quotaAllowsStart = !budgetExhausted && !dailyQuotaExhausted;
  const canStart = sourceReady && searchAreaValid && targetValid && quotaAllowsStart;

  function buildPayload(): AssistRunCreate | null {
    if (!sourceReady) return null;

    let searchArea: AssistSearchArea | null = null;
    if (mode === "geolocate" && hasAreaInput) {
      if (areaShape === "circle") {
        if (!areaCenter) return null;
        searchArea = {
          kind: "circle",
          lat: areaCenter.lat,
          lng: areaCenter.lng,
          radius_m: areaRadiusM,
        };
      } else {
        if (!drawReady(drawHistory.state)) return null;
        const zone = zoneFromVertices(drawHistory.state.vertices);
        searchArea = { kind: "polygon", coordinates: zone.coordinates };
      }
    }

    const target = mode === "prove" ? targetCoords : null;
    if (mode === "prove" && !target) return null;

    const sourceUrl =
      source.kind === "link"
        ? source.link.url.trim() || null
        : source.kind === "upload"
          ? source.directUpload.sourceUrl.trim() || null
          : null;
    const uploadId =
      source.kind === "link"
        ? (source.link.upload?.id ?? null)
        : source.kind === "upload"
          ? (source.directUpload.upload?.id ?? null)
          : null;
    const retryFromRunId =
      uploadId === null && source.kind !== "source" ? (source.reusedRun?.runId ?? null) : null;
    const clipRanges =
      source.shotSelection !== null
        ? buildSelectedClipRanges(source.shotSelection.shots, source.shotSelection.selectedIndices)
        : null;

    return {
      mode,
      source_kind: source.kind,
      source_url: sourceUrl,
      source_posted_at: source.kind === "link" ? source.link.postedAt : null,
      upload_id: uploadId,
      source_id: source.kind === "source" ? (source.matchedSource?.id ?? null) : null,
      retry_from_run_id: retryFromRunId,
      title: null,
      context: context.trim() || null,
      search_area: searchArea,
      target,
      clip_ranges: clipRanges,
    };
  }

  const startLabel = mode === "geolocate" ? "Start geolocation" : "Build proof";

  const missing: { key: string; label: string }[] = [];
  if (source.kind === "link" && source.link.upload === null && source.reusedRun === null) {
    missing.push({ key: "media", label: "Fetched media" });
  } else if (source.kind === "upload") {
    if (!hasUploadMedia) missing.push({ key: "media", label: "Media file" });
    if (!uploadSourceUrlValid) missing.push({ key: "source_url", label: "Source link" });
  } else if (source.kind === "source" && source.matchedSource === null) {
    missing.push({ key: "source", label: "Vidit source" });
  }
  if (!targetValid) {
    missing.push({ key: "target", label: "Target location" });
  }
  if (!searchAreaValid) {
    missing.push({
      key: "area",
      label: areaShape === "polygon" ? "Closed search polygon" : "Search center",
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
      controls={
        <SegmentedControl<AssistMode>
          aria-label="Assist mode"
          options={MODE_OPTIONS}
          value={mode}
          onChange={setMode}
        />
      }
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

      {mode === "geolocate" ? (
        <AssistSearchAreaCard
          shape={areaShape}
          onShapeChange={setAreaShape}
          lat={areaLat}
          setLat={setAreaLat}
          lng={areaLng}
          setLng={setAreaLng}
          radiusM={areaRadiusM}
          setRadiusM={setAreaRadiusM}
          drawHistory={drawHistory}
        />
      ) : (
        <section>
          <SectionEyebrow title="Target location" />
          <Card dense>
            <LocationPicker
              lat={targetLat}
              setLat={setTargetLat}
              lng={targetLng}
              setLng={setTargetLng}
            />
          </Card>
        </section>
      )}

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
