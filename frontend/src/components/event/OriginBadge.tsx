import { Crosshair, FileJson } from "lucide-react";
import type { ReactNode } from "react";

import { AzimutGlyph, BlueskyGlyph, XGlyph } from "@/components/ui/BrandGlyphs";
import { Pill } from "@/components/ui/Pill";
import { EVENT_ORIGIN_LABELS } from "@/lib/eventMeta";
import type { EventOrigin } from "@/types";

function originIcon(origin: EventOrigin | null): ReactNode {
  switch (origin) {
    case "x_bot":
    case "x_archive":
      return <XGlyph size={11} />;
    case "bluesky_bot":
      return <BlueskyGlyph size={11} />;
    case "azimut":
      return <AzimutGlyph size={12} />;
    case "osa":
      return <FileJson size={12} />;
    case "assist":
      return <Crosshair size={12} />;
    default:
      return null;
  }
}

function originLabel(origin: EventOrigin): ReactNode {
  switch (origin) {
    case "x_bot":
      return (
        <>
          <span className="sr-only">X </span>Bot
        </>
      );
    case "x_archive":
      return (
        <>
          <span className="sr-only">X </span>Archive
        </>
      );
    case "bluesky_bot":
      return (
        <>
          <span className="sr-only">Bluesky </span>Bot
        </>
      );
    default:
      return EVENT_ORIGIN_LABELS[origin];
  }
}

/** Compact inline origin mark plus label, for dense item detail lines. */
export function OriginInline({ origin }: { origin: EventOrigin }) {
  const icon = originIcon(origin);
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {icon}
      <span>{originLabel(origin)}</span>
    </span>
  );
}

/**
 * The origin of an imported event: logo plus label as a neutral, non-clickable pill. Returns null
 * for manual or unknown entries.
 */
export function OriginBadge({ origin }: { origin: EventOrigin | null }) {
  const effectiveOrigin = origin && origin !== "manual" ? origin : null;
  if (!effectiveOrigin) return null;

  return (
    <Pill tone="neutral" icon={originIcon(effectiveOrigin)}>
      {originLabel(effectiveOrigin)}
    </Pill>
  );
}
