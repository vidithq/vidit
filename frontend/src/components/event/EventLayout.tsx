"use client";

import { useEffect, useRef, type ReactNode } from "react";

import { SectionHeader, type RecordSlot } from "@/components/records/SectionHeader";
import { PageColumns } from "@/components/ui/PageShell";
import { walkthroughSpotlightClass } from "@/components/ui/Walkthrough";

export type EventTourTarget = "sources" | "location" | "details" | "proof";

export interface EventLayoutSpotlight {
  activeTarget: EventTourTarget;
  card: ReactNode;
}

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
  spotlight,
}: EventLayoutSlots & { spotlight?: EventLayoutSpotlight }) {
  const sourcesRef = useRef<HTMLDivElement>(null);
  const locationRef = useRef<HTMLDivElement>(null);
  const detailsRef = useRef<HTMLDivElement>(null);
  const proofRef = useRef<HTMLDivElement>(null);
  const active = spotlight?.activeTarget ?? null;

  useEffect(() => {
    if (active === "sources") {
      sourcesRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (active === "location") {
      locationRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (active === "details") {
      detailsRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (active === "proof") {
      proofRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    }
  }, [active]);

  return (
    <PageColumns
      main={
        <>
          {spotlight ? (
            <div ref={sourcesRef} className="space-y-3">
              <div className={walkthroughSpotlightClass(active, "sources")}>{sources}</div>
              {active === "sources" && spotlight.card}
            </div>
          ) : (
            sources
          )}
          {proof &&
            (spotlight ? (
              <div ref={proofRef} className="space-y-3">
                <div className={walkthroughSpotlightClass(active, "proof")}>
                  <SectionHeader name="proof" slot={proof} />
                </div>
                {active === "proof" && spotlight.card}
              </div>
            ) : (
              <SectionHeader name="proof" slot={proof} />
            ))}
        </>
      }
      side={
        <>
          {location &&
            (spotlight ? (
              <div ref={locationRef} className="space-y-3">
                <div className={walkthroughSpotlightClass(active, "location")}>
                  <SectionHeader name="location" slot={location} besideScroller />
                </div>
                {active === "location" && spotlight.card}
              </div>
            ) : (
              <SectionHeader name="location" slot={location} besideScroller />
            ))}
          {spotlight ? (
            <div ref={detailsRef} className="space-y-3">
              <div className={walkthroughSpotlightClass(active, "details")}>
                <SectionHeader name="details" slot={details} besideScroller={!location} />
              </div>
              {active === "details" && spotlight.card}
            </div>
          ) : (
            <SectionHeader name="details" slot={details} besideScroller={!location} />
          )}
          {sites && (
            <div className={active ? "opacity-35 transition-opacity" : undefined}>{sites}</div>
          )}
        </>
      }
    />
  );
}
