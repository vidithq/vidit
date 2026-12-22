"use client";

import Link from "next/link";

import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { formatClip, type AssistMode } from "@/lib/assist";
import { pluralNoun } from "@/lib/format";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { TEXT_LINK } from "@/components/ui/styles";
import { inspect, sourceGroups, type AssistSourceValue } from "./assistMedia";

function Selection({ source }: { source: AssistSourceValue }) {
  const { video } = inspect(source);
  return (
    <div className="space-y-2 text-sm">
      {sourceGroups(source).map(({ link, items }, index) => {
        const film = items.find((item) => item === video);
        const photos = items.filter((item) => item.kind === "image");
        if (!film && !photos.length) return null;
        return (
          <div className="space-y-1" key={index}>
            {link && <SourceLabel url={link} variant="link" />}
            {film && video && (
              <div className="text-xs tabular-nums text-neutral-300">
                {video.ranges.length === 0 ||
                (video.ranges.length === 1 &&
                  video.ranges[0][0] === 0 &&
                  video.ranges[0][1] === video.duration)
                  ? "Full video"
                  : video.ranges
                      .map(([start_s, end_s]) => formatClip({ start_s, end_s }))
                      .join(" · ")}
              </div>
            )}
            {photos.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {photos.map((photo) => (
                  /* eslint-disable-next-line @next/next/no-img-element */
                  <img
                    alt={photo.name}
                    key={photo.id}
                    src={photo.src}
                    className="h-10 w-14 rounded object-cover"
                  />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/**
 * Confirmation modal before starting a public geolocation or proof run. States visibility, the
 * analyst's responsibility, verification guidance, and daily quota usage in structured rows.
 */
export function AssistConfirmDialog({
  source,
  mode,
  remaining,
  submitting,
  error,
  onClose,
  onConfirm,
}: {
  source?: AssistSourceValue;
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
    <Dialog title={title} tone="accent" showClose={false} onClose={submitting ? () => {} : onClose}>
      {source && !!source.items.length && <Selection source={source} />}
      <div className="divide-y divide-neutral-800 rounded-md border border-neutral-800 bg-neutral-950/60">
        <div className="space-y-1 px-3.5 py-2.5">
          <p className="text-xs font-medium text-neutral-200">Public on Vidit</p>
          <p className="text-xs text-neutral-400">{visibilityCopy}</p>
        </div>
        <div className="space-y-1 px-3.5 py-2.5">
          <p className="text-xs font-medium text-neutral-200">Your responsibility</p>
          <p className="text-xs text-neutral-400">
            Send only footage that the{" "}
            <Link href="/terms" target="_blank" className={TEXT_LINK}>
              Terms of Service
            </Link>{" "}
            accept. Never use Assist to locate a private person or to prepare an attack.
          </p>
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
