"use client";

import { Suspense, useState } from "react";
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
} from "@/components/assist/AssistSourceCard";
import { LocationPicker } from "@/components/event-form/fields/LocationPicker";
import { useDrawHistory } from "@/components/sites/ZoneEditor";
import { Button } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Textarea } from "@/components/ui/Input";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import {
  ASSIST_CONTEXT_MAX_LEN,
  ASSIST_MODE_LABELS,
  ASSIST_RADIUS_DEFAULT_M,
  ASSIST_RADIUS_MAX_M,
  ASSIST_RADIUS_MIN_M,
  assistErrorMessage,
  assistQuotaRemaining,
  assistRunsPath,
  createAssistRun,
  parseViditSourceId,
  type AssistMode,
  type AssistRunCreate,
  type AssistRunListItem,
  type AssistSearchArea,
  type AssistSourceKind,
} from "@/lib/assist";
import { cleanNumber, coordinatePair, inBounds, pairInputs } from "@/lib/coordinates";
import { assistRunHref } from "@/lib/routes";
import { EMPTY_DRAW, drawReady, zoneFromVertices } from "@/lib/siteZone";

const MODE_OPTIONS: SegmentedControlOption<AssistMode>[] = [
  { value: "geolocate", label: ASSIST_MODE_LABELS.geolocate },
  { value: "prove", label: ASSIST_MODE_LABELS.prove },
];

function clampRadius(raw: string | null): number {
  const n = raw ? cleanNumber(raw) : null;
  if (n === null) return ASSIST_RADIUS_DEFAULT_M;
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

  const initialMode: AssistMode = searchParams.get("mode") === "prove" ? "prove" : "geolocate";
  const prefillLat = cleanNumber(searchParams.get("lat") ?? "");
  const prefillLng = cleanNumber(searchParams.get("lng") ?? "");
  const prefillPair =
    prefillLat !== null && prefillLng !== null && inBounds(prefillLat, prefillLng)
      ? pairInputs({ lat: prefillLat, lng: prefillLng })
      : null;
  const prefillRadius = clampRadius(searchParams.get("radius_m"));
  const rawSourceKind = searchParams.get("source_kind");
  const initialSourceKind: AssistSourceKind =
    rawSourceKind === "osa" || rawSourceKind === "source" || rawSourceKind === "link"
      ? rawSourceKind
      : "link";
  const prefillSourceUrl = searchParams.get("source_url") ?? "";
  const prefillSourceId = parseViditSourceId(searchParams.get("source_id") ?? "");

  const [mode, setMode] = useState<AssistMode>(initialMode);
  const [source, setSource] = useState<AssistSourceValue>({
    kind: initialSourceKind,
    link: { url: prefillSourceUrl, upload: null, mediaIndex: 0, mediaCount: 0 },
    osaFile: null,
    sourceInput: prefillSourceId ?? "",
    matchedSource: null,
  });
  const [context, setContext] = useState("");
  const [areaEnabled, setAreaEnabled] = useState(initialMode === "geolocate" && prefillPair !== null);
  const [areaShape, setAreaShape] = useState<SearchAreaShape>("circle");
  const [areaLat, setAreaLat] = useState(prefillPair?.lat ?? "");
  const [areaLng, setAreaLng] = useState(prefillPair?.lng ?? "");
  const [areaRadiusM, setAreaRadiusM] = useState(prefillRadius);
  const drawHistory = useDrawHistory(EMPTY_DRAW);

  const [targetLat, setTargetLat] = useState(initialMode === "prove" ? (prefillPair?.lat ?? "") : "");
  const [targetLng, setTargetLng] = useState(initialMode === "prove" ? (prefillPair?.lng ?? "") : "");
  const [confirmOpen, setConfirmOpen] = useState(false);

  const { data: recentRuns, loading: recentRunsLoading } = useApiResource<AssistRunListItem[]>(
    user && enabled ? assistRunsPath({ author: user.username, limit: 5 }) : null,
  );

  const submitMutation = useMutation(
    async (payload: AssistRunCreate) =>
      createAssistRun(payload, source.kind === "osa" ? source.osaFile : null),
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
  const hasActiveRun = quota?.has_active_run === true;

  const sourceReady =
    (source.kind === "link" && source.link.upload !== null) ||
    (source.kind === "osa" && source.osaFile !== null) ||
    (source.kind === "source" && source.matchedSource !== null);

  const areaCenter = coordinatePair(areaLat, areaLng);
  const searchAreaValid =
    mode !== "geolocate" ||
    !areaEnabled ||
    (areaShape === "circle" ? areaCenter !== null : drawReady(drawHistory.state));

  const targetCoords = coordinatePair(targetLat, targetLng);
  const targetValid = mode !== "prove" || targetCoords !== null;

  const quotaAllowsStart = !hasActiveRun && (quota === null || remaining > 0);
  const canStart = sourceReady && searchAreaValid && targetValid && quotaAllowsStart;

  function buildPayload(): AssistRunCreate | null {
    if (!sourceReady) return null;

    let searchArea: AssistSearchArea | null = null;
    if (mode === "geolocate" && areaEnabled) {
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

    return {
      mode,
      source_kind: source.kind,
      source_url: source.kind === "link" ? source.link.url.trim() || null : null,
      upload_id: source.kind === "link" ? (source.link.upload?.id ?? null) : null,
      source_id: source.kind === "source" ? (source.matchedSource?.id ?? null) : null,
      title: null,
      context: context.trim() || null,
      search_area: searchArea,
      target,
    };
  }

  const startLabel = mode === "geolocate" ? "Start geolocation" : "Build proof";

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
        <Button
          action="assist"
          variant="primary"
          disabled={!canStart}
          onClick={() => {
            submitMutation.reset();
            setConfirmOpen(true);
          }}
        >
          {startLabel}
        </Button>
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
      {hasActiveRun && (
        <Callout role="status">
          You already have a run in progress. Wait for it to finish or cancel it before starting another.
        </Callout>
      )}
      {!hasActiveRun && quota !== null && remaining === 0 && (
        <Callout role="status">
          You have used all {ASSIST_MODE_LABELS[mode].toLowerCase()} runs for today. Quota resets at 00:00 UTC.
        </Callout>
      )}

      <AssistSourceCard
        value={source}
        onChange={setSource}
        autoLookupSourceId={initialSourceKind === "source" ? prefillSourceId : null}
      />

      <Card as="section" aria-label="Context">
        <SectionEyebrow title="Context" margin="none" />
        <Textarea
          aria-label="Context notes"
          rows={3}
          maxLength={ASSIST_CONTEXT_MAX_LEN}
          value={context}
          onChange={(e) => setContext(e.target.value)}
          placeholder="Optional notes (date, unit, direction, rough location)"
        />
      </Card>

      {mode === "geolocate" ? (
        <AssistSearchAreaCard
          enabled={areaEnabled}
          onToggle={setAreaEnabled}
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
        <Card as="section" aria-label="Target location">
          <SectionEyebrow title="Target location" margin="none" />
          <LocationPicker
            lat={targetLat}
            setLat={setTargetLat}
            lng={targetLng}
            setLng={setTargetLng}
          />
        </Card>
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
