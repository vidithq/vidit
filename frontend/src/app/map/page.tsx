"use client";

import dynamic from "next/dynamic";
import { Suspense, useEffect, useState, useCallback, useRef, useMemo } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  POINT_ADDED_DATE,
  POINT_DRAFT_FLAG,
  POINT_OCCURRED_DATE,
  type EventDetail,
  type MapPoint,
  type PointColumns,
  type PointIds,
} from "@/types";
import { useApiResource } from "@/hooks/useApiResource";
import { apiFetch } from "@/lib/api";
import { SERVER_FAULT, readError, type ReadableError } from "@/lib/errors";
import { appendEventFilterParams } from "@/lib/search";
import { WORLD_BOUNDS, boundsTest, toBboxParam, type MapBounds } from "@/lib/viewport";
import { eventPanelContent } from "@/components/event/EventDetailBody";
import { MapFilters } from "@/components/map/MapFilters";
import { MapSidePanel } from "@/components/map/MapSidePanel";
import { inWindow, showScope, splitShow, type FilterState } from "@/lib/filters";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { WalkthroughCard, type WalkthroughStep } from "@/components/ui/Walkthrough";
import { SitePanel, SitePreview } from "@/components/map/SitePanel";
import { useAuth } from "@/contexts/AuthContext";
import { useMapState } from "@/contexts/MapStateContext";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useWalkthrough } from "@/hooks/useWalkthrough";
import {
  sitePath,
  sitesAsOf,
  sitesPath,
  todayUtc,
  type Site,
  type SiteListItem,
} from "@/lib/sites";

const Map = dynamic(() => import("@/components/map/Map"), { ssr: false });
const SiteLayers = dynamic(
  () => import("@/components/map/SiteLayers").then((m) => m.SiteLayers),
  { ssr: false },
);

// Wait after the last change of the sites date before reading them, so a scrub of the event date
// window settles into one request.
const SITES_DEBOUNCE_MS = 300;
const WORLD_BBOX = toBboxParam(WORLD_BOUNDS);

type MapTourTarget = "filters" | "basemap" | "inspect";

const MAP_TOUR_STEPS: readonly WalkthroughStep<MapTourTarget>[] = [
  {
    target: "filters",
    title: "Filter events and sites",
    body: "Open the Filters panel at the top left to narrow the map by conflict, date range, source kind, analyst, status, or current-version approvals.",
  },
  {
    target: "basemap",
    title: "Switch basemaps, layers, and satellite overlays",
    body: "Click the Basemap button at the bottom left to switch styles, toggle roads, buildings, military areas and airports, or turn on NASA VIIRS daily imagery and FIRMS fire detections.",
  },
  {
    target: "inspect",
    title: "Jump to coordinates or inspect any pin",
    body: "Use Go to coordinates beside the zoom buttons to jump to any latitude and longitude or Google Maps URL. Click any pin or site polygon to read its proof and sources in the side panel.",
  },
];

const MAP_TOUR_TARGETS = MAP_TOUR_STEPS.map((s) => s.target);

function MapWalkthroughOverlay() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const tourRequested = searchParams.get("tour") === "1";

  const tour = useWalkthrough({
    tourId: "map",
    userId: user?.id ?? null,
    targets: MAP_TOUR_TARGETS,
    autoOpen: false,
    requested: tourRequested && !!user,
    onClearRequest: () => router.replace("/map", { scroll: false }),
  });

  if (!user || tour.activeStep === null) return null;

  return (
    <div className="pointer-events-auto absolute bottom-6 right-4 z-1000 w-[min(25rem,calc(100vw-2rem))] sm:right-6">
      <WalkthroughCard
        steps={MAP_TOUR_STEPS}
        step={tour.activeStep}
        label="Map walkthrough"
        guideHref="/guide/tour#map-and-search"
        guideLabel="Read the map guide"
        pointer="none"
        className="mt-0"
        onPrev={tour.prev}
        onNext={tour.next}
        onDismiss={tour.dismiss}
      />
    </div>
  );
}

/** The points filters of a filter state: every filter but the Show pick and the date windows,
 *  which apply in memory. */
function pointsQuery(filters: FilterState): string {
  const params = new URLSearchParams();
  appendEventFilterParams(params, {
    ...filters,
    show: [],
    eventFrom: "",
    eventTo: "",
    addedFrom: "",
    addedTo: "",
  });
  return params.toString();
}

/** One half of the map's points: `columns` draws them, `ids` names them. */
function pointsPath(part: "columns" | "ids", query: string): string {
  return query ? `/events/points/${part}?${query}` : `/events/points/${part}`;
}

/** The columns as point tuples. A point has an empty id until `ids` answers the same version. */
function toMapPoints(columns: PointColumns, ids: PointIds | null): MapPoint[] {
  const names = ids?.version === columns.version ? ids.ids : null;
  return columns.lat.map((lat, i) => [
    names?.[i] ?? "",
    lat,
    columns.lng[i],
    columns.occurred_date[i],
    columns.added_date[i],
    columns.draft[i],
  ]);
}

/** The points of the picked statuses (every status when none is picked): the client counterpart
 *  of `?status=`. The points endpoints serve live `geolocated` and `draft` rows only. */
function pointsOfStatuses(points: MapPoint[], statuses: string[]): MapPoint[] {
  if (statuses.length === 0) return points;
  return points.filter((p) =>
    statuses.includes(p[POINT_DRAFT_FLAG] === 1 ? "draft" : "geolocated"),
  );
}

export default function HomePage() {
  // Navigation-surviving state lives in MapStateContext; the page reads only filter values (setters live with MapFilters).
  const {
    viewState,
    setViewState,
    selectedId,
    setSelectedId,
    filters,
    selectedSiteId,
    setSelectedSiteId,
  } = useMapState();

  // The columns the map draws, with the filters they were read under. The whole world loads at
  // once, so a pan, a zoom or a rotation reads nothing.
  const [loaded, setLoaded] = useState<{ query: string; columns: PointColumns } | null>(null);
  const [ids, setIds] = useState<PointIds | null>(null);
  // The last points read failed: an empty map must not read as a map with nothing on it.
  const [pointsError, setPointsError] = useState<ReadableError | null>(null);
  // Bumped to run the same points read again: by Retry, and once when the ids answer another
  // version than the columns.
  const [pointsAttempt, setPointsAttempt] = useState(0);
  const versionRetriedRef = useRef(false);
  // Key of the latest settled points read: loading is derived from key mismatch instead of a synchronous effect setState.
  const [settledPointsKey, setSettledPointsKey] = useState<string | null>(null);
  // The visible rectangle: the panel counts what it holds, and the export takes it as its box.
  const [viewport, setViewport] = useState<MapBounds | null>(null);
  const shown = showScope(filters.show);
  const sitesShown = shown.others;
  // Keyed on the selection in context, so returning to the map re-reads it.
  const detail = useApiResource<EventDetail>(
    selectedId ? `/events/${selectedId}` : null,
  );
  const siteDetail = useApiResource<Site>(
    sitesShown && selectedSiteId ? sitePath(selectedSiteId) : null,
  );
  const [sites, setSites] = useState<SiteListItem[]>([]);
  // The zone a site shows is the one valid at the end of the event date window.
  const asOf = sitesAsOf(filters.eventTo, todayUtc());
  // Keyed on the serialized filters: the Show pick and the date windows apply in memory, so
  // changing them must not refetch.
  const serverFilters = pointsQuery(filters);
  const pointsKey = `${serverFilters}|${pointsAttempt}`;
  const loading = settledPointsKey !== pointsKey;

  const retryPoints = useCallback(() => {
    versionRetriedRef.current = false;
    setPointsAttempt((n) => n + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<PointColumns>(pointsPath("columns", serverFilters), { signal: controller.signal })
      .then((columns) => {
        if (controller.signal.aborted) return;
        setLoaded({ query: serverFilters, columns });
        setPointsError(null);
        setSettledPointsKey(pointsKey);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setPointsError(readError(err));
        setSettledPointsKey(pointsKey);
      });

    return () => controller.abort();
  }, [serverFilters, pointsKey]);

  // The ids load once the columns are drawn: a pin needs its id only for a click or a hover.
  useEffect(() => {
    if (!loaded) return;
    const controller = new AbortController();
    apiFetch<PointIds>(pointsPath("ids", loaded.query), { signal: controller.signal })
      .then((next) => {
        if (controller.signal.aborted) return;
        if (next.version === loaded.columns.version) {
          versionRetriedRef.current = false;
          setIds(next);
        } else if (!versionRetriedRef.current) {
          // The points changed between the two reads: read both again.
          versionRetriedRef.current = true;
          setPointsAttempt((n) => n + 1);
        } else {
          setPointsError(SERVER_FAULT);
        }
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setPointsError(readError(err));
      });

    return () => controller.abort();
  }, [loaded]);

  const points = useMemo(() => (loaded ? toMapPoints(loaded.columns, ids) : []), [loaded, ids]);

  // Every site loads at once, like the points: a site is a point in the clusters, and one that
  // came in with a pan would regroup them.
  useDebouncedEffect(
    () => {
      if (!sitesShown) return;
      const controller = new AbortController();
      apiFetch<SiteListItem[]>(sitesPath(WORLD_BBOX, asOf), { signal: controller.signal })
        .then(setSites)
        .catch(() => {});
      return () => controller.abort();
    },
    [sitesShown, asOf],
    SITES_DEBOUNCE_MS,
  );

  const mapSites = useMemo(() => (sitesShown ? sites : []), [sites, sitesShown]);

  const renderSitePreview = useCallback(
    (id: string) => {
      const site = sites.find((s) => s.id === id);
      return site ? <SitePreview site={site} /> : null;
    },
    [sites],
  );

  // One panel at a time: a pin closes the site panel, a site closes the event panel.
  const selectEvent = useCallback(
    (id: string | null) => {
      setSelectedSiteId(null);
      setSelectedId(id);
    },
    [setSelectedId, setSelectedSiteId],
  );
  const selectSite = useCallback(
    (id: string) => {
      setSelectedId(null);
      setSelectedSiteId(id);
    },
    [setSelectedId, setSelectedSiteId],
  );

  // The Show field and both timeline windows filter client-side (`POINT_DRAFT_FLAG`, event and
  // added dates); a point with no event date is never dropped by its window.
  const statusFiltered = useMemo(
    () => (shown.events ? pointsOfStatuses(points, splitShow(filters.show).statuses) : []),
    [points, filters.show, shown.events],
  );
  const { eventFrom, eventTo, addedFrom, addedTo } = filters;
  const visiblePoints = useMemo(
    () =>
      statusFiltered.filter(
        (p) =>
          inWindow(p[POINT_OCCURRED_DATE], eventFrom, eventTo) &&
          inWindow(p[POINT_ADDED_DATE], addedFrom, addedTo),
      ),
    [statusFiltered, eventFrom, eventTo, addedFrom, addedTo],
  );

  // The panel describes the visible rectangle: its timelines and its count follow the camera.
  const inView = useMemo(() => {
    if (!viewport) return { panelPoints: statusFiltered, count: visiblePoints.length + mapSites.length };
    const holds = boundsTest(viewport);
    const within = ([, lat, lng]: MapPoint) => holds(lat, lng);
    return {
      panelPoints: statusFiltered.filter(within),
      count:
        visiblePoints.filter(within).length +
        mapSites.filter((site) => holds(site.centroid.lat, site.centroid.lng)).length,
    };
  }, [viewport, statusFiltered, visiblePoints, mapSites]);

  return (
    <div className="h-dvh w-screen relative overflow-hidden bg-neutral-950">
      <Map
        points={visiblePoints}
        selectedId={selectedId}
        onPointClick={selectEvent}
        sites={mapSites}
        selectedSiteId={selectedSiteId}
        className="map-fullscreen"
        center={{ lat: viewState.latitude, lng: viewState.longitude }}
        zoom={viewState.zoom}
        onViewChange={setViewState}
        onBoundsChange={setViewport}
        goToControl
      >
        {sitesShown && (
          <SiteLayers
            sites={mapSites}
            selectedId={selectedSiteId}
            onSelect={selectSite}
            renderPreview={renderSitePreview}
          />
        )}
      </Map>

      <MapFilters
        points={inView.panelPoints}
        count={inView.count}
        loading={loading}
        bbox={viewport && toBboxParam(viewport)}
      />

      {pointsError && (
        <div className="absolute inset-x-4 bottom-24 z-1000 mx-auto max-w-sm shadow-lg sm:bottom-8">
          <ErrorNotice error={pointsError} onRetry={retryPoints} />
        </div>
      )}

      {/* One side panel slot: the event or the site selected, both on `MapSidePanel`. */}
      {selectedId ? (
        <MapSidePanel
          // Keyed by event so per-event state (report form, optimistic flags) starts clean.
          key={selectedId}
          resource={detail}
          content={eventPanelContent}
          onClose={() => setSelectedId(null)}
        />
      ) : sitesShown && selectedSiteId ? (
        <SitePanel resource={siteDetail} onClose={() => setSelectedSiteId(null)} />
      ) : null}

      <Suspense fallback={null}>
        <MapWalkthroughOverlay />
      </Suspense>
    </div>
  );
}
