"use client";

import { useApiResource } from "@/hooks/useApiResource";
import { fetchCaseSequence } from "@/lib/cases";
import type { ReadableError } from "@/lib/errors";
import type { EventListItem } from "@/types";

/** A case's items in reading order, walked once via `useApiResource` (`Link: rel="next"` walk). */
export function useCaseSequence(id: string): {
  items: EventListItem[] | null;
  error: ReadableError | null;
  loading: boolean;
  refetch: () => void;
} {
  const { data, error, loading, refetch } = useApiResource<EventListItem[]>(
    id ? `/cases/${id}/events` : null,
    (_path, signal) => fetchCaseSequence(id, signal),
    "Failed to read this case",
  );
  return {
    items: data,
    error,
    // An empty id reads as loading while route params resolve.
    loading: !id || loading,
    refetch,
  };
}
