import { ExternalLink, FileJson } from "lucide-react";
import type { ReactNode } from "react";

import { AzimutGlyph, XGlyph } from "@/components/ui/BrandGlyphs";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { EVENT_ORIGIN_LABELS } from "@/lib/eventMeta";
import { safeHostname } from "@/lib/format";
import type { EventOrigin } from "@/types";

function originIcon(origin: EventOrigin | null): ReactNode {
  switch (origin) {
    case "x_bot":
    case "x_archive":
      return <XGlyph size={11} />;
    case "azimut":
      return <AzimutGlyph size={12} />;
    case "osa":
      return <FileJson size={12} />;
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
 * The origin of an imported event: logo plus label as a neutral, non-clickable pill. Renders as
 * an outbound link only when a URL is passed without an imported origin (such as a bot-opened
 * request). Returns null for manual or unknown entries without a URL.
 */
export function OriginBadge({
  origin,
  url,
  className,
}: {
  origin: EventOrigin | null;
  url?: string | null;
  className?: string;
}) {
  const effectiveOrigin = origin && origin !== "manual" ? origin : null;
  if (!effectiveOrigin && !url) return null;

  if (effectiveOrigin) {
    return (
      <Pill tone="neutral" icon={originIcon(effectiveOrigin)}>
        {originLabel(effectiveOrigin)}
      </Pill>
    );
  }

  return (
    <OutboundLink
      href={url!}
      title={url!}
      className={cn(
        TEXT_LINK,
        "relative z-20 inline-flex min-w-0 items-center gap-1.5 font-medium",
        className,
      )}
    >
      <span className="truncate">{safeHostname(url!)}</span>
      <ExternalLink size={12} className="shrink-0 opacity-70" aria-hidden />
    </OutboundLink>
  );
}
