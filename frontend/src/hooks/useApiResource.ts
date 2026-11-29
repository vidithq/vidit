import { useCallback, useEffect, useEffectEvent, useState } from "react";
import { apiFetch } from "@/lib/api";
import { readError, type ReadableError } from "@/lib/errors";

interface FetchResult<T> {
  data: T | null;
  error: ReadableError | null;
  // Which path this result answers; a result kept across a path change is stale.
  path: string | null;
}

export interface ApiResource<T> {
  data: T | null;
  error: ReadableError | null;
  loading: boolean;
  refetch: () => void;
}

export type ResourceLoader<T> = (path: string, signal: AbortSignal) => Promise<T>;

const EMPTY = { data: null, error: null, path: null };

/** Declarative GET for page data: fetches `path` (or runs custom `loader`) on mount and change,
 * aborts in-flight on unmount or change, and skips while `path` is `null`. */
export function useApiResource<T>(
  path: string | null,
  loader?: ResourceLoader<T>,
  fallback?: string,
): ApiResource<T> {
  const [result, setResult] = useState<FetchResult<T>>(EMPTY);
  const [generation, setGeneration] = useState(0);

  // Adjusted during render: React's pattern for state that follows a prop.
  const [lastPath, setLastPath] = useState(path);
  if (path !== lastPath) {
    setLastPath(path);
    if (path === null) setResult(EMPTY);
  }

  const refetch = useCallback(() => {
    setResult((prev) => (prev.error === null ? prev : EMPTY));
    setGeneration((g) => g + 1);
  }, []);

  const runLoader = useEffectEvent((target: string, signal: AbortSignal) =>
    loader ? loader(target, signal) : apiFetch<T>(target, { signal }),
  );
  const formatError = useEffectEvent((e: unknown) => readError(e, fallback));

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    runLoader(path, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setResult({ data, error: null, path });
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setResult({
          data: null,
          error: formatError(e),
          path,
        });
      });
    return () => controller.abort();
  }, [path, generation]);

  const fresh = result.path === path ? result : null;
  return {
    data: fresh ? fresh.data : null,
    error: fresh ? fresh.error : null,
    loading: path !== null && fresh === null,
    refetch,
  };
}
