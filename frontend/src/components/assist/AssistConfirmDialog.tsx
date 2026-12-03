"use client";

import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { type AssistMode } from "@/lib/assist";
import { pluralNoun } from "@/lib/format";

/**
 * Confirmation modal before starting a public geolocation or proof run. States visibility,
 * verification guidance, and daily quota usage in three structured rows.
 */
export function AssistConfirmDialog({
  mode,
  remaining,
  submitting,
  error,
  onClose,
  onConfirm,
}: {
  mode: AssistMode;
  remaining: number;
  submitting: boolean;
  error: string | null;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const isGeolocate = mode === "geolocate";
  const title = isGeolocate ? "Start public geolocation run?" : "Start public proof run?";
  const visibilityCopy = isGeolocate
    ? "Source, context, search area, and result are visible to everyone and listed on your profile."
    : "Source, context, target location, and result are visible to everyone and listed on your profile.";
  const modeNoun = isGeolocate ? "geolocate" : "proof";
  const quotaCopy = `Uses 1 of ${remaining} ${modeNoun} ${pluralNoun(remaining, "run")} left today (typically takes 4 to 8 min).`;

  return (
    <Dialog
      title={title}
      tone="accent"
      showClose={false}
      onClose={submitting ? () => {} : onClose}
    >
      <div className="divide-y divide-neutral-800 rounded-md border border-neutral-800 bg-neutral-950/60">
        <div className="space-y-1 px-3.5 py-2.5">
          <p className="text-xs font-medium text-neutral-200">Public on Vidit</p>
          <p className="text-xs text-neutral-400">{visibilityCopy}</p>
        </div>
        <div className="space-y-1 px-3.5 py-2.5">
          <p className="text-xs font-medium text-neutral-200">Automated analysis</p>
          <p className="text-xs text-neutral-400">
            Results can be incomplete or wrong; verify the proof before publishing to the map.
          </p>
        </div>
        <div className="space-y-1 px-3.5 py-2.5">
          <p className="text-xs font-medium text-neutral-200">Daily quota</p>
          <p className="text-xs text-neutral-400">{quotaCopy}</p>
        </div>
      </div>

      <ErrorNotice error={error} />

      <div className="flex items-center justify-end gap-2">
        <Button action="cancel" variant="ghost" disabled={submitting} onClick={onClose}>
          Cancel
        </Button>
        <Button action="assist" variant="primary" disabled={submitting} onClick={onConfirm}>
          {submitting ? "Starting…" : "Confirm and start"}
        </Button>
      </div>
    </Dialog>
  );
}
