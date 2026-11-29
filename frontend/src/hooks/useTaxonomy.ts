"use client";

import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";

import { apiFetch } from "@/lib/api";
import { useApiResource } from "@/hooks/useApiResource";
import type { Conflict, Tag } from "@/types";
import type { ReadableError } from "@/lib/errors";

/** Fetches the full conflict list and suggested conflicts for selectors. */
export function useConflicts(enabled = true) {
  const {
    data: conflictsData,
    error: conflictsError,
    refetch: reloadConflicts,
  } = useApiResource<Conflict[]>(enabled ? "/conflicts" : null);
  const { data: suggestedConflictsData } = useApiResource<Conflict[]>(
    enabled ? "/conflicts/suggested" : null,
  );

  // Stable references: `?? []` would mint a new array each render.
  const conflicts = useMemo(() => conflictsData ?? [], [conflictsData]);
  const suggestedConflicts = useMemo(
    () => suggestedConflictsData ?? [],
    [suggestedConflictsData],
  );

  return { conflicts, suggestedConflicts, conflictsError, reloadConflicts };
}

export interface TaxonomyState {
  /** Fetched whole once (~800 rows), filtered client-side. */
  conflicts: Conflict[];
  /** `GET /conflicts/suggested`, empty until loaded or when the load fails. */
  suggestedConflicts: Conflict[];
  /** Null once the conflicts are loaded; otherwise the message to surface. */
  blockedMessage: string | null;
  /** Live tags plus the pickers' local appends (a new tag lands without a refetch). */
  tags: Tag[];
  setTags: Dispatch<SetStateAction<Tag[]>>;
  /** `GET /tags/suggested`, empty until loaded or when the load fails. */
  suggestedTags: Tag[];
  reloadConflicts: () => void;
  conflictsError: ReadableError | null;
}

/** Fetches conflict and tag vocabularies shared across event forms and review queues. */
export function useTaxonomy(enabled = true): TaxonomyState {
  // useState, not useApiResource: the pickers append created tags via setTags.
  const [tags, setTags] = useState<Tag[]>([]);
  const { conflicts, suggestedConflicts, conflictsError, reloadConflicts } =
    useConflicts(enabled);
  const { data: suggestedData } = useApiResource<Tag[]>(enabled ? "/tags/suggested" : null);
  const suggestedTags = useMemo(() => suggestedData ?? [], [suggestedData]);

  useEffect(() => {
    if (!enabled) return;
    apiFetch<Tag[]>("/tags")
      .then(setTags)
      .catch(() => {});
  }, [enabled]);

  const blockedMessage =
    conflicts.length > 0
      ? null
      : conflictsError
        ? "Couldn’t load the required Conflict options. Use Retry above, or reload the page."
        : "Still loading the required Conflict options. Give it a moment and try again.";

  return {
    conflicts,
    suggestedConflicts,
    blockedMessage,
    tags,
    setTags,
    suggestedTags,
    reloadConflicts,
    conflictsError,
  };
}
