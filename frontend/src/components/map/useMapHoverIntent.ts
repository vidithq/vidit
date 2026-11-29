"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { isCoarsePointer } from "@/lib/pointer";
import { PREVIEW_INTENT_MS } from "./MapPreviewCard";

/**
 * Delays a hover preview by `PREVIEW_INTENT_MS` so sweeping across markers flashes
 * nothing, cancels pending timers on target changes or unmount, and suppresses hover
 * previews on coarse pointers or when disabled.
 */
export function useMapHoverIntent<T>({
  enabled = true,
  resetKey,
  onTargetChange,
  onIntent,
}: {
  enabled?: boolean;
  resetKey?: unknown;
  onTargetChange?: (target: T | null) => void;
  onIntent?: (target: T) => void;
} = {}) {
  const [state, setState] = useState<{ target: T; key: unknown; visible: boolean } | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const resetKeyRef = useRef(resetKey);
  const onTargetChangeRef = useRef(onTargetChange);
  const onIntentRef = useRef(onIntent);

  useEffect(() => {
    resetKeyRef.current = resetKey;
    onTargetChangeRef.current = onTargetChange;
    onIntentRef.current = onIntent;
  }, [resetKey, onTargetChange, onIntent]);

  const setHover = useCallback(
    (raw: T | null) => {
      const next = raw && (!enabled || isCoarsePointer()) ? null : raw;
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      onTargetChangeRef.current?.(next);
      if (!next) {
        setState(null);
        return;
      }
      const key = resetKeyRef.current;
      setState({ target: next, key, visible: false });
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        if (resetKeyRef.current !== key) return;
        setState((cur) =>
          cur && cur.target === next && cur.key === key ? { ...cur, visible: true } : cur,
        );
        onIntentRef.current?.(next);
      }, PREVIEW_INTENT_MS);
    },
    [enabled],
  );

  useEffect(
    () => () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    },
    [resetKey],
  );

  return {
    hover: state && state.visible && state.key === resetKey ? state.target : null,
    setHover,
  };
}
