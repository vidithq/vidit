import type { ReactNode } from "react";
import { FilePen } from "lucide-react";

import { ITEM_KINDS } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";

export type RecordKind = "event" | "source" | "site" | "case" | "assist";

/** Neutral record-kind badge for detail page subtitles and import previews. */
export function RecordTypePill({ kind }: { kind: RecordKind }) {
  const { label, icon: Icon } = ITEM_KINDS[kind];
  return (
    <Pill tone="neutral" icon={<Icon size={11} />}>
      {label}
    </Pill>
  );
}

/** Accent Draft pill shared across events and v0 draft sources. */
export function DraftPill() {
  return (
    <Pill tone="accent" icon={<FilePen size={11} />}>
      Draft
    </Pill>
  );
}

/**
 * Unified detail-page header subtitle under the H1: author byline, neutral record type pill, and
 * any non-normal status or subtype pills (Draft, Closed, or site kind).
 */
export function RecordSubtitle({
  byline,
  kind,
  badges,
}: {
  byline?: ReactNode;
  kind: RecordKind;
  badges?: ReactNode;
}) {
  return (
    <span className="flex flex-wrap items-center gap-2">
      {byline}
      <RecordTypePill kind={kind} />
      {badges}
    </span>
  );
}
