"use client";

import { createClientStore } from "./clientStorage";

/**
 * Browser-local record of accounts that have finished or skipped the first-run Assist walkthrough.
 * Stored as an array of user ids so multiple accounts on one browser each see the tour once.
 */
const ASSIST_TOUR_EVENT = "vidit:assist-tour-seen-changed";
const MAX_STORED_USERS = 20;

const store = createClientStore<string[]>({
  key: "vidit:assist-tour-seen",
  event: ASSIST_TOUR_EVENT,
  format: "json",
  fallback: [],
  parse: (value) =>
    Array.isArray(value) && value.every((entry) => typeof entry === "string" && entry.length > 0)
      ? value
      : null,
});

export function markAssistTourSeen(userId: string): void {
  const current = store.get();
  if (current.includes(userId)) return;
  store.set([...current.slice(-(MAX_STORED_USERS - 1)), userId]);
}

export function useAssistTourSeen(userId: string | null): boolean {
  const seen = store.useValue();
  return userId !== null && seen.includes(userId);
}
