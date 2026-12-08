"use client";

import { useState } from "react";

import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import {
  checkSource,
  isImageryDevice,
  type ImageryProvider,
  type SourceCheck,
  type SourceDraft,
} from "@/lib/sources";

// "Analyst paused typing" threshold, as the duplicate probe.
const CHECK_DEBOUNCE_MS = 500;

/**
 * The imagery provider check of a satellite or aircraft source editor, run as the analyst types
 * (`POST /sources/check`): each provider a link opens, with how a reader reopens the image and
 * the credit it carries. Renders nothing for another capture device, and an empty live region
 * while the check has not answered or failed: it is advice, never a gate.
 */
export function SourceImageryCheck({ draft }: { draft: SourceDraft }) {
  const [check, setCheck] = useState<SourceCheck | null>(null);
  const captureDevice = draft.captureDevice;
  const fields = isImageryDevice(captureDevice)
    ? JSON.stringify([
        captureDevice,
        draft.capturedDate,
        draft.capturedTime,
        draft.links.map((link) => [link.url.trim(), link.snapshotUrl.trim()]),
      ])
    : null;

  useDebouncedEffect(
    () => {
      if (!isImageryDevice(captureDevice)) {
        setCheck(null);
        return;
      }
      let live = true;
      checkSource({ ...draft, captureDevice })
        .then((result) => {
          if (live) setCheck(result);
        })
        .catch(() => {
          if (live) setCheck(null);
        });
      return () => {
        live = false;
      };
    },
    [fields],
    CHECK_DEBOUNCE_MS
  );

  if (fields === null) return null;
  const providers = new Map<string, ImageryProvider>();
  for (const { provider } of check?.links ?? []) {
    if (provider) providers.set(provider.id, provider);
  }
  return (
    <div className="space-y-2 empty:hidden" aria-live="polite">
      {[...providers.values()].map((provider) => (
        <div key={provider.id} className="space-y-0.5 text-xs">
          <p className="font-medium text-neutral-200">{provider.name}</p>
          <p className="text-neutral-400">{provider.help}</p>
          {provider.credit && <p className="text-neutral-500">Credit: {provider.credit}</p>}
        </div>
      ))}
    </div>
  );
}
