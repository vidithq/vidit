"use client";

import { useCallback, useSyncExternalStore } from "react";

/** Subscribes to a browser-local preference across same-tab custom events and cross-tab storage events. */
export function useClientPreference<T>(
  getSnapshot: () => T,
  event: string,
  getServerSnapshot: () => T,
): T {
  const subscribe = useCallback(
    (callback: () => void) => {
      window.addEventListener(event, callback);
      window.addEventListener("storage", callback);
      return () => {
        window.removeEventListener(event, callback);
        window.removeEventListener("storage", callback);
      };
    },
    [event],
  );
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

export interface ClientStore<T> {
  /** The stored value, or `fallback` when absent, invalid, or server-side. */
  get(): T;
  /** The value this browser saved, or `null` when absent or invalid. */
  saved(): T | null;
  set(value: T): void;
  clear(): void;
  event: string;
  useValue(): T;
}

const storeResets = new Set<() => void>();

/** Clears cached snapshots and storage fallback latches for every store created so far. */
export function resetClientStores(): void {
  for (const reset of storeResets) reset();
}

/**
 * Shared localStorage store supporting raw strings (optionally reflected onto `<html data-*>`) and
 * validated JSON payloads, with cached snapshot identity and in-memory fallback when storage throws.
 */
export function createClientStore<T>(config: {
  key: string;
  fallback: T;
  format?: "string" | "json";
  /** camelCase `dataset` key (e.g. `theme` for `data-theme`); raw string stores only. */
  attribute?: string;
  event?: string;
  parse: (value: unknown) => T | null;
  serialize?: (value: T) => string;
}): ClientStore<T> {
  const {
    key,
    fallback,
    format = "string",
    attribute,
    event = `${key}-changed`,
    parse,
    serialize = (value: T) => (format === "json" ? JSON.stringify(value) : String(value)),
  } = config;

  let cached: { raw: string | null; value: T | null } = { raw: null, value: null };
  let memoryOnly = false;
  storeResets.add(() => {
    cached = { raw: null, value: null };
    memoryOnly = false;
  });

  function decode(raw: string): T | null {
    try {
      const input = format === "json" ? (JSON.parse(raw) as unknown) : raw;
      return parse(input);
    } catch {
      return null;
    }
  }

  function saved(): T | null {
    if (typeof window === "undefined") return null;
    if (memoryOnly) return cached.value;
    let raw: string | null;
    try {
      raw = window.localStorage.getItem(key);
    } catch {
      memoryOnly = true;
      return cached.value;
    }
    if (raw === cached.raw) return cached.value;
    const value = raw === null ? null : decode(raw);
    cached = { raw, value };
    return value;
  }

  function get(): T {
    return saved() ?? fallback;
  }

  function set(value: T): void {
    if (typeof window === "undefined") return;
    const raw = serialize(value);
    cached = { raw, value };
    try {
      window.localStorage.setItem(key, raw);
      memoryOnly = false;
    } catch {
      memoryOnly = true;
    }
    if (attribute !== undefined && typeof document !== "undefined") {
      document.documentElement.dataset[attribute] = raw;
    }
    window.dispatchEvent(new Event(event));
  }

  function clear(): void {
    if (typeof window === "undefined") return;
    cached = { raw: null, value: null };
    try {
      window.localStorage.removeItem(key);
      memoryOnly = false;
    } catch {
      memoryOnly = true;
    }
    if (attribute !== undefined && typeof document !== "undefined") {
      delete document.documentElement.dataset[attribute];
    }
    window.dispatchEvent(new Event(event));
  }

  const useValue = () => useClientPreference(get, event, () => fallback);

  return { get, saved, set, clear, event, useValue };
}

export function writeSessionJson(key: string, value: unknown): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore unavailable or full session storage.
  }
}

export function consumeSessionJson(key: string): unknown {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(key);
    window.sessionStorage.removeItem(key);
    return raw ? (JSON.parse(raw) as unknown) : null;
  } catch {
    return null;
  }
}
