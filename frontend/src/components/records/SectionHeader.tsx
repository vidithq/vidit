import type { ReactNode } from "react";

import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { cn } from "@/lib/cn";
import type { Concept } from "@/lib/fieldHelp";

/** Shared section headings and help concepts across events and sites. */
export const RECORD_SECTIONS = {
  sources: { title: "Sources", concept: "sources" },
  proof: { title: "Proof", concept: "section_proof" },
  location: { title: "Location", concept: "section_location" },
  details: { title: "Details", concept: "section_details" },
  sites: { title: "Linked sites", concept: "event_sites" },
} as const satisfies Record<string, { title: string; concept: Concept }>;

export type RecordSectionName = keyof typeof RECORD_SECTIONS;

export interface RecordSlot {
  content: ReactNode;
  invalid?: boolean;
  aside?: ReactNode;
}

/** A record section under its eyebrow (`besideScroller` aligns with a scroller's 32px header). */
export function SectionHeader({
  name,
  slot,
  besideScroller = false,
  concept = RECORD_SECTIONS[name].concept,
}: {
  name: Exclude<RecordSectionName, "sources">;
  slot: RecordSlot;
  besideScroller?: boolean;
  concept?: Concept;
}) {
  const { title } = RECORD_SECTIONS[name];
  const eyebrow = (
    <SectionEyebrow
      title={title}
      concept={concept}
      invalid={slot.invalid}
      besideScroller={besideScroller && !slot.aside}
      margin={slot.aside ? "none" : "md"}
    />
  );
  return (
    <section>
      {slot.aside ? (
        // Keep aside out of the heading's accessible name.
        <div className={cn("mb-3 flex items-center gap-1.5", besideScroller && "h-8")}>
          {eyebrow}
          {slot.aside}
        </div>
      ) : (
        eyebrow
      )}
      {slot.content}
    </section>
  );
}
