"use client";

import { createClientStore } from "./clientStorage";

export type TourId = "assist" | "assist-shots" | "submit" | "site" | "map";

/**
 * Browser-local record of interactive walkthroughs each account has finished or skipped.
 * Entries store `<tourId>:<userId>` so multiple accounts on one browser each see first-run tours once.
 */
const TOURS_SEEN_EVENT = "vidit:tours-seen-changed";
const MAX_STORED_ENTRIES = 60;

const store = createClientStore<string[]>({
  key: "vidit:tours-seen",
  event: TOURS_SEEN_EVENT,
  format: "json",
  fallback: [],
  parse: (value) =>
    Array.isArray(value) && value.every((entry) => typeof entry === "string" && entry.length > 0)
      ? value
      : null,
});

function entryKey(tourId: TourId, userId: string): string {
  return `${tourId}:${userId}`;
}

export function markTourSeen(tourId: TourId, userId: string): void {
  const key = entryKey(tourId, userId);
  const current = store.get();
  if (current.includes(key)) return;
  store.set([...current.slice(-(MAX_STORED_ENTRIES - 1)), key]);
}

export function useTourSeen(tourId: TourId, userId: string | null): boolean {
  const seen = store.useValue();
  return userId !== null && seen.includes(entryKey(tourId, userId));
}
