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
  onTargetChange,
  onIntent,
}: {
  enabled?: boolean;
  onTargetChange?: (target: T | null) => void;
  onIntent?: (target: T) => void;
} = {}) {
  const [target, setTarget] = useState<T | null>(null);
  const [visible, setVisible] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onTargetChangeRef = useRef(onTargetChange);
  const onIntentRef = useRef(onIntent);

  useEffect(() => {
    onTargetChangeRef.current = onTargetChange;
    onIntentRef.current = onIntent;
  }, [onTargetChange, onIntent]);

  const setHover = useCallback(
    (raw: T | null) => {
      const next = raw && (!enabled || isCoarsePointer()) ? null : raw;
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      setTarget(next);
      setVisible(false);
      onTargetChangeRef.current?.(next);
      if (!next) return;
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        setVisible(true);
        onIntentRef.current?.(next);
      }, PREVIEW_INTENT_MS);
    },
    [enabled],
  );

  useEffect(
    () => () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    },
    [],
  );

  return {
    hover: visible ? target : null,
    setHover,
  };
}
