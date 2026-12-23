"use client";

import { useState } from "react";
import { markTourSeen, useTourSeen, type TourId } from "@/lib/tutorialPreference";

/**
 * Coordinates one interactive walkthrough's open state, stepping, and per-account persistence.
 * Opens automatically when `autoOpen` holds and the account has not seen `tourId`, or whenever
 * explicitly requested (for example via `?tour=1` from a guide page).
 */
export function useWalkthrough<Target extends string>({
  tourId,
  userId,
  targets,
  autoOpen,
  requested,
  onTargetEnter,
  onClearRequest,
}: {
  tourId: TourId;
  userId: string | null;
  targets: readonly Target[];
  autoOpen: boolean;
  requested: boolean;
  onTargetEnter?: (target: Target) => void;
  onClearRequest?: () => void;
}) {
  const seen = useTourSeen(tourId, userId);
  const [step, setStep] = useState<number | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [prevRequested, setPrevRequested] = useState(requested);

  // A new explicit `?tour=1` request on an already-mounted page clears an earlier dismissal.
  if (requested !== prevRequested) {
    setPrevRequested(requested);
    if (requested) {
      setDismissed(false);
      setStep(0);
    }
  }

  const shouldAutoOpen = step === null && !dismissed && (requested || (autoOpen && !seen));
  const activeStep = step ?? (shouldAutoOpen ? 0 : null);
  const activeTarget: Target | null = activeStep !== null ? targets[activeStep] : null;

  function goTo(next: number) {
    const clamped = Math.max(0, Math.min(targets.length - 1, next));
    onTargetEnter?.(targets[clamped]);
    setStep(clamped);
  }

  function dismiss() {
    setStep(null);
    setDismissed(true);
    if (userId) markTourSeen(tourId, userId);
    if (requested) onClearRequest?.();
  }

  return {
    activeStep,
    activeTarget,
    prev: () => {
      if (activeStep !== null) goTo(activeStep - 1);
    },
    next: () => {
      if (activeStep !== null) goTo(activeStep + 1);
    },
    dismiss,
  };
}
