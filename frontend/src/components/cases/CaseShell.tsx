"use client";

import type { ComponentProps, ReactNode } from "react";

import { RecordShell } from "@/components/records/RecordShell";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { ACTION_ICONS } from "@/components/ui/Button";
import { DetailCard, DetailPills, DetailRow } from "@/components/ui/DetailRow";
import { PageColumns } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { caseSpanLabel, eventCountLabel } from "@/lib/cases";
import { formatDate } from "@/lib/format";

/**
 * The one shell of a case: the case page and both case forms render it and fill its slots.
 */
export function CaseShell({
  title,
  titleField,
  owner,
  backFallback,
  actions,
  below,
  panels,
  main,
  side,
  form,
}: {
  title: string;
  titleField?: ReactNode;
  owner: ComponentProps<typeof AuthorByline>["author"];
  backFallback?: string;
  actions: ReactNode;
  below?: ReactNode;
  panels?: ReactNode;
  main: ReactNode;
  side: ReactNode;
  form?: ComponentProps<"form">;
}) {
  return (
    <RecordShell
      title={title}
      titleField={titleField}
      backFallback={backFallback}
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <AuthorByline author={owner} avatar />
          <Pill tone="neutral" icon={<ACTION_ICONS.collect size={11} />}>
            Case
          </Pill>
        </span>
      }
      actions={{ pinned: actions, below }}
      panels={panels}
      form={form}
    >
      <PageColumns stickySide main={main} side={side} />
    </RecordShell>
  );
}

/**
 * The side column's Details section: event count, date span, derived tags, and creation date.
 */
export function CaseDetails({
  count,
  first,
  last,
  tags = [],
  created,
}: {
  count: number;
  first: string | null;
  last: string | null;
  tags?: { id: string; name: string }[];
  created?: string;
}) {
  const span = caseSpanLabel(first, last);
  return (
    <section>
      <SectionEyebrow title="Details" />
      <DetailCard>
        <DetailRow label="Events" value={eventCountLabel(count)} />
        {span && <DetailRow label="Span" value={span} />}
        {tags.length > 0 && (
          <DetailRow label="Tags" align="start">
            <DetailPills items={tags} />
          </DetailRow>
        )}
        {created && <DetailRow label="Created" value={formatDate(created)} />}
      </DetailCard>
    </section>
  );
}
