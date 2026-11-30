"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { ArrowRight, X } from "lucide-react";

import type { ApiResource } from "@/hooks/useApiResource";
import { cn } from "@/lib/cn";
import { formatCoordinates } from "@/lib/coordinates";
import { EVENT_FIELDS } from "@/lib/eventMeta";
import type { Concept } from "@/lib/fieldHelp";
import type { Source } from "@/lib/sources";
import { Button } from "@/components/ui/Button";
import { CARD_FRAME } from "@/components/ui/Card";
import { DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { RECORD_SECTIONS } from "@/components/records/SectionHeader";
import { SourceBlocks } from "@/components/sources/SourceBlock";
import { PageLoading } from "@/components/ui/PageShell";

/** What one record shows in the map's side panel, an event's or a site's. */
export interface MapPanelContent {
  /** The record's name, linked to its page. */
  title: string;
  href: string;
  /** The line under the title: who documents the record. */
  byline: ReactNode;
  /** The Sources block, as the event page's source blocks. */
  sources: Source[];
  /** The Location block's Coordinates row; null reads Unknown. */
  coords: { lat: number; lng: number } | null;
  /** The `?` of the Location and Details eyebrows and of the Coordinates row, the event's when
   *  absent. */
  concepts?: { location: Concept; details: Concept; coordinates: Concept };
  /** The Details block's rows. */
  details: ReactNode;
  /** A block after the Details, the event's proof. */
  footer?: ReactNode;
}

const EVENT_CONCEPTS = {
  location: RECORD_SECTIONS.location.concept,
  details: RECORD_SECTIONS.details.concept,
  coordinates: EVENT_FIELDS.coordinates.concept,
};

export interface MapSidePanelProps<T> {
  /** The read from `useApiResource`: one prop so no caller drops the error. `data` is null while
   * loading or after a failed load. */
  resource: ApiResource<T>;
  onClose: () => void;
  content: (data: T) => MapPanelContent;
}

/** The panel's blocks under its heading: the sources, the event page's Location and Details
 *  sections, only denser, then the footer. */
export function MapPanelBody({
  content: { title, sources, coords, concepts = EVENT_CONCEPTS, details, footer },
}: {
  content: MapPanelContent;
}) {
  return (
    <>
      <div className="relative z-20" data-panel-nested="">
        <SourceBlocks sources={sources} alt={title} compact />
      </div>
      <div className="space-y-2">
        <SectionEyebrow
          as="h3"
          margin="none"
          title={RECORD_SECTIONS.location.title}
          concept={concepts.location}
        />
        <DetailRow
          {...EVENT_FIELDS.coordinates}
          concept={concepts.coordinates}
          compact
          className="text-sm"
        >
          {coords ? (
            <span className="text-neutral-200 font-mono text-xs">
              {formatCoordinates(coords.lat, coords.lng)}
            </span>
          ) : (
            <span className="text-neutral-200">Unknown</span>
          )}
        </DetailRow>
      </div>
      <div className="space-y-2">
        <SectionEyebrow
          as="h3"
          margin="none"
          title={RECORD_SECTIONS.details.title}
          concept={concepts.details}
        />
        <div className="space-y-2 text-sm">{details}</div>
      </div>
      {footer && <div className="relative z-20">{footer}</div>}
    </>
  );
}

/**
 * The map's side panel, for an event and a site alike: the whole loaded panel links to the
 * record, with a neutral title and trailing arrow, the byline under it, then `MapPanelBody`.
 * `max-h-[calc(100dvh-4.5rem)]`, not a pinned `bottom-14`, so the panel shrinks to its content
 * yet caps and scrolls when long (4.5rem = top-4 plus 3.5rem clearance for the bottom pill).
 * `dvh` so the cap follows the iOS URL bar.
 *
 * Below `sm` it is a bottom sheet: a 384px card pinned right runs off a 375px viewport. It spans
 * the width, caps at 60dvh, scrolls its own content, and covers the map's zoom control while open.
 *
 * The display cutout is part of the box (docs/design.md, Phone chrome): margins from `sm` up, and
 * padding on the sheet's three edges.
 */
export function MapSidePanel<T>({
  resource,
  onClose,
  content,
}: MapSidePanelProps<T>) {
  const { data, error, loading, refetch } = resource;

  const panel = error === null && !loading && data ? content(data) : null;

  return (
    <div
      className={cn(
        CARD_FRAME,
        "group/panel overflow-y-auto absolute top-4 right-4 sm:safe-mt sm:safe-mr max-h-[calc(100dvh-4.5rem)] z-1000 w-96 max-sm:top-auto max-sm:bottom-0 max-sm:inset-x-0 max-sm:w-auto max-sm:max-h-[60dvh] max-sm:rounded-b-none max-sm:border-x-0 max-sm:safe-pb max-sm:safe-pl max-sm:safe-pr max-sm:border-b-0",
        panel && "transition-colors [&:not(:has([data-panel-nested]:hover))]:hover:border-orange-500/40",
      )}
    >
      {/* Sheet grab bar (phone): the sheet has no top edge against the map. Centred to clear the
          close button; decorative. */}
      <div className="sm:hidden flex justify-center py-2" aria-hidden="true">
        <div className="h-1 w-9 rounded-full bg-neutral-600" />
      </div>

      <Button
        icon
        variant="ghost"
        onClick={onClose}
        aria-label="Close detail panel"
        title="Close detail panel"
        className="absolute top-3 right-3 z-20"
      >
        <X size={16} />
      </Button>

      {error !== null ? (
        // `min-h-32` matches the loading box so the chrome holds still; `pr-12` clears the close button.
        <div className="p-4 space-y-3 min-h-32 pr-12">
          <ErrorNotice error={error} onRetry={refetch} />
        </div>
      ) : loading ? (
        <div className="flex items-center justify-center h-full min-h-32">
          <PageLoading variant="line" />
        </div>
      ) : panel ? (
        <div className="relative p-4 space-y-4">
          <Link
            href={panel.href}
            aria-label={panel.title}
            className="absolute inset-0 z-10 m-0 rounded-[inherit]"
          />
          <div className="space-y-2">
            {/* `pr-6` on the heading alone: the absolute close button overlaps it, and the byline
                stays flush. The whole panel links to the record; no external glyph
                (ArchivedCopies marks external only). */}
            <h2 className="text-lg font-medium text-neutral-100 pr-6">
              {panel.title}
              {/* ArrowRight, the in-app navigation glyph; inline so it rides the last line of a wrapped title. */}
              <ArrowRight
                size={14}
                aria-hidden="true"
                className="ml-1 inline align-[-2px] text-neutral-400 transition-colors group-[:hover:not(:has([data-panel-nested]:hover))]/panel:text-orange-400"
              />
            </h2>
            <div className="relative z-20 w-fit text-xs text-neutral-400">{panel.byline}</div>
          </div>
          <MapPanelBody content={panel} />
        </div>
      ) : null}
    </div>
  );
}
