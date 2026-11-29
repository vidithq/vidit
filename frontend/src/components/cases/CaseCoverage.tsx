"use client";

import dynamic from "next/dynamic";
import { useMemo } from "react";

import { LocationCard } from "@/components/records/LocationCard";
import { EmptyState } from "@/components/ui/EmptyState";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { casePoints, type PickableEvent } from "@/lib/cases";
import { pointsBounds } from "@/lib/viewport";

// MapLibre touches `window` at module scope, so it never server-renders.
const Map = dynamic(() => import("@/components/map/Map"), { ssr: false });

/**
 * The Coverage section on `/cases/[id]` and the case forms: frames every mappable event on the
 * map together, highlights `activeId` when a list row is hovered or focused, and forwards pin
 * clicks to `onPointClick`. When no event carries coordinates, renders `emptyMessage` if provided
 * or hides the section.
 */
export function CaseCoverage({
  events,
  activeId = null,
  onPointClick,
  emptyMessage,
}: {
  events: PickableEvent[];
  /** Event highlighted on the map (for example, a hovered row in the list). */
  activeId?: string | null;
  /** Clicking a pin on the map (for example, navigating to the event page). */
  onPointClick?: (id: string) => void;
  /** Shown when no event carries coordinates (edit or create form). When omitted, hides the section. */
  emptyMessage?: string;
}) {
  const points = useMemo(() => casePoints(events), [events]);
  const bounds = useMemo(() => pointsBounds(points), [points]);

  if (!bounds) {
    if (!emptyMessage) return null;
    return (
      <section>
        <SectionEyebrow title="Coverage" />
        <EmptyState>{emptyMessage}</EmptyState>
      </section>
    );
  }

  return (
    <section>
      <SectionEyebrow title="Coverage" />
      <LocationCard
        map={
          <Map
            points={points}
            selectedId={activeId}
            fitBounds={bounds}
            onPointClick={onPointClick}
            embedded
          />
        }
      />
    </section>
  );
}
