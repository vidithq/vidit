"use client";

import type { ReactNode, Ref } from "react";

import { CoordinateValue } from "@/components/records/CoordinateActions";
import { DetailRow } from "@/components/ui/DetailRow";
import { META_LINE } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { EVENT_FIELDS } from "@/lib/eventMeta";
import type { Concept } from "@/lib/fieldHelp";

/**
 * Shared map card across events, sites, cases, location pickers, and zone contour editing:
 * optional top header (toolbar + hint), map canvas, optional footer rows, and validation ring.
 */
export function LocationCard({
  header,
  map,
  mapClassName = "h-56",
  field,
  coords,
  coordinatesConcept = EVENT_FIELDS.coordinates.concept,
  rows,
  below,
  footer = [],
  invalid = false,
  label,
  ref,
}: {
  header?: ReactNode;
  map: ReactNode;
  mapClassName?: string;
  field?: ReactNode;
  coords?: { lat: number; lng: number } | null;
  coordinatesConcept?: Concept;
  rows?: ReactNode;
  below?: ReactNode;
  footer?: string[];
  invalid?: boolean;
  label?: string;
  ref?: Ref<HTMLDivElement>;
}) {
  const foot = !!field || !!coords || !!rows || !!below || footer.length > 0;
  const Wrapper = label ? "section" : "div";

  return (
    <Wrapper
      ref={ref}
      aria-label={label}
      className={cn(
        "scroll-mt-20 rounded-lg border",
        invalid ? "border-red-500/60" : "border-neutral-700",
      )}
    >
      {header && <div className="overflow-hidden rounded-t-lg">{header}</div>}
      <div
        className={cn(
          "overflow-hidden",
          mapClassName,
          !header && "rounded-t-lg",
          !foot && "rounded-b-lg",
        )}
      >
        {map}
      </div>
      {foot && (
        // Overflow stays off the footer card so row `?` tooltips are not clipped.
        <div className="divide-y divide-neutral-800 rounded-b-lg border-t border-neutral-800 bg-neutral-900">
          {field && <div className="space-y-1.5 p-4">{field}</div>}
          {coords && (
            <DetailRow
              label={EVENT_FIELDS.coordinates.label}
              concept={coordinatesConcept}
              align="center"
              wrapLabel
            >
              <CoordinateValue lat={coords.lat} lng={coords.lng} />
            </DetailRow>
          )}
          {rows}
          {below}
          {footer.length > 0 && (
            <p className={`${META_LINE} flex-wrap gap-x-3 px-4 py-2.5`}>
              {footer.map((line) => (
                <span key={line}>{line}</span>
              ))}
            </p>
          )}
        </div>
      )}
    </Wrapper>
  );
}
