"use client";

import type { ComponentProps, ReactNode } from "react";

import { EventLayout, type EventLayoutSlots } from "@/components/event/EventLayout";
import { RecordShell, type RecordShellActions } from "@/components/records/RecordShell";
import type { PageShell } from "@/components/ui/PageShell";

export type EventShellActions = RecordShellActions;

export function EventShell({
  title,
  titleField,
  byline,
  backFallback,
  onBack,
  actions,
  panels,
  body,
  rail,
  railLabel,
  narrowRail,
}: {
  title: ReactNode;
  titleField?: ReactNode;
  byline?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  body?: EventLayoutSlots;
  rail?: ReactNode;
  railLabel?: string;
  narrowRail?: ComponentProps<typeof PageShell>["narrowRail"];
}) {
  return (
    <RecordShell
      title={title}
      titleField={titleField}
      subtitle={byline}
      backFallback={backFallback}
      onBack={onBack}
      actions={actions}
      panels={panels}
      rail={rail}
      railLabel={railLabel}
      narrowRail={narrowRail}
    >
      {body && <EventLayout {...body} />}
    </RecordShell>
  );
}
