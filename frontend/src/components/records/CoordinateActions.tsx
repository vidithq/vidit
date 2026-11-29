"use client";

import { Copy, ExternalLink } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { CopyButton } from "@/components/ui/CopyButton";
import { IconLink } from "@/components/ui/IconLink";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { cn } from "@/lib/cn";
import { formatCoordinates, mapsUrl } from "@/lib/coordinates";

const MAP_LINK = "View on Maps";
const SMALL_SHAPE = "sm:size-6";

export function CoordinateActions({
  lat,
  lng,
  problem = null,
  small = false,
}: {
  lat: number | null;
  lng: number | null;
  problem?: string | null;
  small?: boolean;
}) {
  const point = lat === null || lng === null ? null : { lat, lng };
  const shape = small ? SMALL_SHAPE : "";
  const mark = small ? 12 : 14;
  const noMapLink = problem ? `No map link. ${problem}` : "No map link";

  return (
    <span className={cn("inline-flex items-center gap-1", small && "-my-1.5")}>
      {point ? (
        <IconLink
          external
          variant="secondary"
          href={mapsUrl(point.lat, point.lng)}
          label={MAP_LINK}
          className={shape}
          icon={<ExternalLink size={mark} />}
        />
      ) : (
        <Button
          icon
          variant="secondary"
          disabled
          aria-label={noMapLink}
          className={shape}
        >
          <ExternalLink size={mark} />
        </Button>
      )}
      <CopyCoordinates point={point} className={shape} mark={mark} />
    </span>
  );
}

export function CoordinateValue({
  lat,
  lng,
  compact = false,
}: {
  lat: number;
  lng: number;
  compact?: boolean;
}) {
  return (
    <span
      className={cn(
        "ml-auto flex shrink-0 items-center justify-end whitespace-nowrap",
        compact ? "gap-x-1" : "gap-x-2",
      )}
    >
      <span className={cn("font-mono text-neutral-200", compact ? "text-xs" : "text-sm")}>
        {formatCoordinates(lat, lng, compact ? 4 : 6)}
      </span>
      <CoordinateActions lat={lat} lng={lng} small={compact} />
    </span>
  );
}

function CopyCoordinates({
  point,
  className,
  mark,
}: {
  point: { lat: number; lng: number } | null;
  className: string;
  mark: number;
}) {
  const { copied, copy } = useCopyToClipboard();
  return (
    <CopyButton
      label="Copy coordinates"
      announce="Coordinates copied"
      icon={<Copy size={mark} />}
      variant="secondary"
      className={className}
      copied={copied}
      disabled={point === null}
      onClick={() => {
        if (point) void copy(formatCoordinates(point.lat, point.lng));
      }}
    />
  );
}
