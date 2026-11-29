"use client";

import { useMemo, useState } from "react";
import { AlertTriangle } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { coordinatePair } from "@/lib/coordinates";
import { formatDistance } from "@/lib/format";
import { eventItem } from "@/components/items";
import type { PossibleDuplicate } from "@/types";
import { Item } from "@/components/ui/Item";
import { WARNING_CALLOUT } from "@/components/ui/styles";

// "User paused typing" threshold.
const DUPLICATE_PROBE_DEBOUNCE_MS = 500;

interface DuplicateProbeProps {
  lat: string;
  lng: string;
  sourceUrl: string;
  eventDate: string;
}

/**
 * Possible-duplicate probe and inline warning, fired after a debounce on change
 * of coords, source URL or event date. The backend drops unusable legs (none
 * usable returns []), so it is safe to call while typing. Renders nothing until
 * candidates surface; never blocks submission.
 */
export function DuplicateProbe({
  lat,
  lng,
  sourceUrl,
  eventDate,
}: DuplicateProbeProps) {
  const [hits, setHits] = useState<PossibleDuplicate[]>([]);

  // Null when this edit can't be probed: missing or out-of-range coords (the always-on proximity leg), or no source URL and no event date.
  const query = useMemo(() => {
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
  }, [lat, lng, sourceUrl, eventDate]);

  // Not debounced: an unprobeable edit drops the warning on the keystroke.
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
          // Drop failures (429 from rapid edits, 5xx, network) without clearing
          // hits, so a transient 429 doesn't wipe a warning in view.
        });
      return () => controller.abort();
    },
    [query],
    DUPLICATE_PROBE_DEBOUNCE_MS,
  );

  if (hits.length === 0) return null;
  return <DuplicateWarning hits={hits} />;
}

/**
 * Inline warning listing duplicate candidates; each row opens the existing
 * geolocation in a new tab to keep the in-progress form. The card is amber;
 * clickable affordances stay orange (`design.md`).
 */
function DuplicateWarning({ hits }: { hits: PossibleDuplicate[] }) {
  return (
    <section
      className={`rounded-md p-4 space-y-3 ${WARNING_CALLOUT}`}
      aria-live="polite"
    >
      <header className="flex items-start gap-2 text-amber-200">
        <AlertTriangle size={16} className="shrink-0 mt-0.5" />
        <div className="space-y-1">
          <h2 className="text-sm font-medium">
            {hits.length === 1
              ? "1 possibly related geolocation"
              : `${hits.length} possibly related geolocations`}
          </h2>
          <p className="text-xs text-amber-200/80">
            Same area + matching source or event date. Check before
            submitting; submission isn&apos;t blocked.
          </p>
        </div>
      </header>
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
    </section>
  );
}
