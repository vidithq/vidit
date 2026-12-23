"use client";

import { useEffect, useRef, type ReactNode } from "react";

import { SectionHeader, type RecordSlot } from "@/components/records/SectionHeader";
import { PageColumns } from "@/components/ui/PageShell";
import { WALKTHROUGH_DIM_CLASS, walkthroughSpotlightClass } from "@/components/ui/Walkthrough";

export type EventTourTarget = "sources" | "location" | "details" | "proof";

/** The body of `EventShell`, filled the same way by the event page and the forms. */
export interface EventLayoutSlots {
  sources: ReactNode;
  proof?: RecordSlot | null;
  details: RecordSlot;
  location?: RecordSlot | null;
  sites?: ReactNode;
}

/** Two-column body grid of `EventShell` pinning Sources, Proof, Location, Details, and Sites. */
export function EventLayout({
  sources,
  proof,
  details,
  location,
  sites,
  activeTourTarget = null,
}: EventLayoutSlots & { activeTourTarget?: EventTourTarget | null }) {
  const sourcesRef = useRef<HTMLDivElement>(null);
  const locationRef = useRef<HTMLDivElement>(null);
  const detailsRef = useRef<HTMLDivElement>(null);
  const proofRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (activeTourTarget === "sources") {
      sourcesRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (activeTourTarget === "location") {
      locationRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    } else if (activeTourTarget === "details") {
      detailsRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    } else if (activeTourTarget === "proof") {
      proofRef.current?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    }
  }, [activeTourTarget]);

  return (
    <PageColumns
      main={
        <>
          {activeTourTarget ? (
            <div ref={sourcesRef} className={walkthroughSpotlightClass(activeTourTarget, "sources")}>
              {sources}
            </div>
          ) : (
            sources
          )}
          {proof &&
            (activeTourTarget ? (
              <div ref={proofRef} className={walkthroughSpotlightClass(activeTourTarget, "proof")}>
                <SectionHeader name="proof" slot={proof} />
              </div>
            ) : (
              <SectionHeader name="proof" slot={proof} />
            ))}
        </>
      }
      side={
        <>
          {location &&
            (activeTourTarget ? (
              <div ref={locationRef} className={walkthroughSpotlightClass(activeTourTarget, "location")}>
                <SectionHeader name="location" slot={location} besideScroller />
              </div>
            ) : (
              <SectionHeader name="location" slot={location} besideScroller />
            ))}
          {activeTourTarget ? (
            <div ref={detailsRef} className={walkthroughSpotlightClass(activeTourTarget, "details")}>
              <SectionHeader name="details" slot={details} besideScroller={!location} />
            </div>
          ) : (
            <SectionHeader name="details" slot={details} besideScroller={!location} />
          )}
          {sites && (
            <div className={activeTourTarget ? WALKTHROUGH_DIM_CLASS : undefined}>{sites}</div>
          )}
        </>
      }
    />
  );
}
