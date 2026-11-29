import type { ComponentProps, ReactNode } from "react";

import { SectionHeader, type RecordSlot } from "@/components/records/SectionHeader";
import { PageColumns } from "@/components/ui/PageShell";
import { cn } from "@/lib/cn";

export type EventSlot = RecordSlot;

/** The body of `EventShell`, filled the same way by the event page and the forms. */
export interface EventLayoutSlots {
  sources: ReactNode;
  proof?: RecordSlot | null;
  details: RecordSlot;
  location?: RecordSlot | null;
  sites?: ReactNode;
  form?: ComponentProps<"form">;
}

/** Two-column body grid of `EventShell` pinning Sources, Proof, Location, Details, and Sites. */
export function EventLayout({
  sources,
  proof,
  details,
  location,
  sites,
  form,
}: EventLayoutSlots) {
  const columns = (
    <PageColumns
      main={
        <>
          {sources}
          {proof && <SectionHeader name="proof" slot={proof} />}
        </>
      }
      side={
        <>
          {location && <SectionHeader name="location" slot={location} besideScroller />}
          <SectionHeader name="details" slot={details} besideScroller={!location} />
          {sites}
        </>
      }
    />
  );
  return form ? (
    <form {...form} className={cn("contents", form.className)}>
      {columns}
    </form>
  ) : (
    columns
  );
}
