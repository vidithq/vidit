"use client";

import { useMemo, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { coordinatePair } from "@/lib/coordinates";
import { formatDistance } from "@/lib/format";
import { eventItem } from "@/components/items";
import type { PossibleDuplicate } from "@/types";
import { Item } from "@/components/ui/Item";

// "User paused typing" threshold.
const DUPLICATE_PROBE_DEBOUNCE_MS = 500;

interface DuplicateProbeParams {
  enabled?: boolean;
  lat: string;
  lng: string;
  sourceUrl: string;
  eventDate: string;
}

/**
 * Silent background possible-duplicate probe, fired after a debounce on change of coords,
 * source URL, or event date. Surfaces hits in the submit action-click confirmation dialog
 * rather than inline while editing.
 */
export function useDuplicateProbe({
  enabled = true,
  lat,
  lng,
  sourceUrl,
  eventDate,
}: DuplicateProbeParams): PossibleDuplicate[] {
  const [hits, setHits] = useState<PossibleDuplicate[]>([]);

  // Null when this edit can't be probed: disabled, missing or out-of-range coords (the always-on
  // proximity leg), or no source URL and no event date.
  const query = useMemo(() => {
    if (!enabled) return null;
    const pair = coordinatePair(lat, lng);
    if (!pair) return null;
    if (!sourceUrl && !eventDate) return null;
    const params = new URLSearchParams({
      lat: pair.lat.toString(),
      lng: pair.lng.toString(),
    });
    if (sourceUrl) params.set("source_url", sourceUrl);
    if (eventDate) params.set("occurred_date", eventDate);
    return params.toString();
  }, [enabled, lat, lng, sourceUrl, eventDate]);

  // Not debounced: an unprobeable edit drops stale hits on the keystroke.
  const [lastQuery, setLastQuery] = useState(query);
  if (query !== lastQuery) {
    setLastQuery(query);
    if (query === null && hits.length > 0) setHits([]);
  }

  useDebouncedEffect(
    () => {
      if (query === null) return;
      const controller = new AbortController();
      apiFetch<PossibleDuplicate[]>(`/events/possible-duplicates?${query}`, {
        signal: controller.signal,
      })
        .then((rows) => {
          if (controller.signal.aborted) return;
          setHits(rows);
        })
        .catch(() => {
          // Drop failures (429 from rapid edits, 5xx, network) without clearing hits,
          // so a transient 429 does not wipe previously matched candidates.
        });
      return () => controller.abort();
    },
    [query],
    DUPLICATE_PROBE_DEBOUNCE_MS,
  );

  return hits;
}

export function duplicateMatchesHeading(count: number): string {
  return count === 1
    ? "1 possibly related geolocation"
    : `${count} possibly related geolocations`;
}

/**
 * Neutral dialog-body list of duplicate candidates; each row opens the existing geolocation
 * in a new tab so the analyst keeps the in-progress form.
 */
export function DuplicateMatchesList({ hits }: { hits: readonly PossibleDuplicate[] }) {
  if (hits.length === 0) return null;
  return (
    <ul className="space-y-1">
      {hits.map((hit) => (
        <li key={hit.id}>
          <Item
            variant="compact"
            {...eventItem(hit)}
            place={formatDistance(hit.distance_m)}
            newTab
          />
        </li>
      ))}
    </ul>
  );
}
