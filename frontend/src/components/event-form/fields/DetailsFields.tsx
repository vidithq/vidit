"use client";

import type { Dispatch, SetStateAction } from "react";
import { ExternalLink } from "lucide-react";

import { OriginBadge } from "@/components/event/OriginBadge";
import type { TaxonomyState } from "@/hooks/useTaxonomy";
import { Card } from "@/components/ui/Card";
import { DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { DateTimeInput } from "@/components/ui/DateTimeInput";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK } from "@/components/ui/styles";
import { TagPicker } from "@/components/event-form/TagPicker";
import { cn } from "@/lib/cn";
import { EVENT_FIELDS, provenanceLabel } from "@/lib/eventMeta";
import type { EventOrigin } from "@/types";

interface DetailsFieldsProps {
  eventDate: string;
  setEventDate: (v: string) => void;
  /** "HH:MM", UTC. */
  eventTime: string;
  setEventTime: (v: string) => void;
  /** Where an imported row entered Vidit. Hidden for manual events without an origin URL. */
  origin?: EventOrigin | null;
  /** The post or external URL an imported row came from. Shown read-only. */
  originUrl?: string | null;
  /** The row carries `requested_by`: the link reads "Requested from". */
  openedAsRequest?: boolean;
  /** The two catalogue fetches (`useTaxonomy`) the conflict and tag fields pick from. */
  taxonomy: TaxonomyState;
  selectedTagIds: string[];
  setSelectedTagIds: Dispatch<SetStateAction<string[]>>;
  selectedConflictIds: string[];
  setSelectedConflictIds: Dispatch<SetStateAction<string[]>>;
  /** Flags the conflict a publish misses (red label and outline). */
  conflictInvalid?: boolean;
}

/** The Details card of every event form, in the order of the event page's Details card: when
 *  the event happened, the read-only origin of an imported row, then the conflicts and the tags,
 *  under the conflicts' retryable load error. */
export function DetailsFields({
  eventDate,
  setEventDate,
  eventTime,
  setEventTime,
  origin,
  originUrl,
  openedAsRequest = false,
  taxonomy,
  selectedTagIds,
  setSelectedTagIds,
  selectedConflictIds,
  setSelectedConflictIds,
  conflictInvalid = false,
}: DetailsFieldsProps) {
  const effectiveOrigin = origin && origin !== "manual" ? origin : null;
  const showOrigin = Boolean(effectiveOrigin || originUrl);

  return (
    <Card dense>
      {/* One line at every width: two shrinking columns, in the side column and at 320px. */}
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-4">
        {/* Optional: an empty date reads as "Unknown". */}
        <div className="space-y-1.5">
          <FieldLabel {...EVENT_FIELDS.occurred_date} htmlFor="occurred_date" />
          <DateTimeInput
            id="occurred_date"
            type="date"
            value={eventDate}
            onChange={(e) => setEventDate(e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <FieldLabel {...EVENT_FIELDS.occurred_time} htmlFor="occurred_time" />
          <DateTimeInput
            id="occurred_time"
            type="time"
            value={eventTime}
            onChange={(e) => setEventTime(e.target.value)}
          />
        </div>
      </div>

      {showOrigin && (
        <DetailRow
          {...EVENT_FIELDS.origin}
          label={provenanceLabel(openedAsRequest && Boolean(originUrl))}
          align="center"
          className="px-0 py-0"
        >
          {openedAsRequest && originUrl ? (
            <OutboundLink
              href={originUrl}
              title={originUrl}
              className={cn(
                TEXT_LINK,
                "inline-flex min-w-0 items-center gap-1.5 text-sm font-medium",
              )}
            >
              <span className="truncate">{originUrl}</span>
              <ExternalLink size={12} className="shrink-0 opacity-70" aria-hidden />
            </OutboundLink>
          ) : (
            <OriginBadge origin={effectiveOrigin} url={originUrl} className="text-sm" />
          )}
        </DetailRow>
      )}
      {taxonomy.conflictsError && (
        <ErrorNotice
          error={{ ...taxonomy.conflictsError, title: "Couldn't load the Conflict options" }}
          onRetry={taxonomy.reloadConflicts}
        />
      )}
      <TagPicker
        tags={taxonomy.tags}
        setTags={taxonomy.setTags}
        suggestedTags={taxonomy.suggestedTags}
        selectedTagIds={selectedTagIds}
        setSelectedTagIds={setSelectedTagIds}
        conflicts={taxonomy.conflicts}
        suggestedConflicts={taxonomy.suggestedConflicts}
        selectedConflictIds={selectedConflictIds}
        setSelectedConflictIds={setSelectedConflictIds}
        conflictInvalid={conflictInvalid}
      />
    </Card>
  );
}
