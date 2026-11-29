"use client";

import { useCallback, useMemo } from "react";

import { POINT_ADDED_DATE, POINT_OCCURRED_DATE, type MapPoint } from "@/types";
import { OsaExportMenu } from "@/components/osa/OsaExportMenu";
import { CARD_FRAME } from "@/components/ui/Card";
import { FilterCard, FilterSheetBar, type FilterPanelProps } from "@/components/filters/FilterPanel";
import { dayCounts, inWindow, showScope, type FilterPatch } from "@/lib/filters";
import { useFilterSurface } from "@/components/filters/useFilterSurface";
import { useMapState } from "@/contexts/MapStateContext";
import { cn } from "@/lib/cn";
import { downloadEventsOsa } from "@/lib/osa";

/**
 * The map's filter panel, bound to `MapStateContext`. From `lg` up it is the `<FilterCard>`
 * floating over the map, closed until the viewer opens it. Below `lg` it is the
 * phone's filter bar over the map, whose button opens the panel in a sheet. The timelines count
 * the points in memory, so a scrub or playback never refetches.
 */
export function MapFilters({
  points,
  count,
  loading,
  bbox,
}: {
  /** The points the Show field leaves, before the date windows. */
  points: MapPoint[];
  /** The points and sites the map draws under every filter. */
  count: number;
  loading: boolean;
  /** The current viewport bounds (`west,south,east,north`), null until the map reports bounds. */
  bbox: string | null;
}) {
  const {
    filters,
    setFilters,
    eventPlaying,
    setEventPlaying,
    addedPlaying,
    setAddedPlaying,
  } = useMapState();

  const { panel } = useFilterSurface("map", { store: [filters, setFilters] });
  const { onPatch: patchFilters, onClear: clearFilters } = panel;
  const onPatch: FilterPatch = useCallback(
    (patch) => {
      patchFilters(patch);
      if (patch.eventFrom === "" && patch.eventTo === "") setEventPlaying(false);
      if (patch.addedFrom === "" && patch.addedTo === "") setAddedPlaying(false);
    },
    [patchFilters, setEventPlaying, setAddedPlaying],
  );
  const onClear = () => {
    clearFilters();
    setEventPlaying(false);
    setAddedPlaying(false);
  };

  const { eventFrom, eventTo, addedFrom, addedTo } = filters;
  const timelines = useMemo(
    () => ({
      eventDate: dayCounts(
        points
          .filter((p) => inWindow(p[POINT_ADDED_DATE], addedFrom, addedTo))
          .map((p) => p[POINT_OCCURRED_DATE]),
      ),
      added: dayCounts(
        points
          .filter((p) => inWindow(p[POINT_OCCURRED_DATE], eventFrom, eventTo))
          .map((p) => p[POINT_ADDED_DATE]),
      ),
    }),
    [points, eventFrom, eventTo, addedFrom, addedTo],
  );

  const props: FilterPanelProps = {
    ...panel,
    onPatch,
    onClear,
    timelines,
    playback: {
      eventDate: { playing: eventPlaying, setPlaying: setEventPlaying },
      added: { playing: addedPlaying, setPlaying: setAddedPlaying },
    },
  };

  const canExport = bbox !== null && showScope(filters.show).events;
  const exportMap = (format: "json" | "zip") =>
    downloadEventsOsa(format, { ...filters, bbox: bbox ?? undefined });

  return (
    <>
      <FilterCard
        {...props}
        count={count}
        loading={loading}
        className="absolute top-4 left-[72px] z-1000 w-72 safe-mt safe-ml max-lg:hidden"
        // Stops above the map's bottom-left controls (zoom, locate, basemap) and scrolls the rest.
        bodyClassName="max-h-[calc(100dvh-11rem)] overflow-y-auto"
      />
      <div
        className={cn(
          CARD_FRAME,
          "absolute top-4 left-[368px] z-1000 p-1 safe-mt safe-ml max-lg:hidden",
        )}
      >
        <OsaExportMenu
          variant="ghost"
          align="start"
          disabled={!canExport}
          panelClassName="z-1100"
          onExport={exportMap}
        />
      </div>
      <div
        className={cn(
          CARD_FRAME,
          "absolute top-4 right-4 left-16 z-1000 w-fit p-2 safe-mt safe-mr sm:left-[72px] lg:hidden",
        )}
      >
        <FilterSheetBar
          {...props}
          count={count}
          loading={loading}
          actions={
            <OsaExportMenu
              iconOnly
              disabled={!canExport}
              panelClassName="z-1100"
              onExport={exportMap}
            />
          }
        />
      </div>
    </>
  );
}
