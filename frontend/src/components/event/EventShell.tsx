"use client";

import type { ReactNode } from "react";

import { EventLayout, type EventLayoutSlots } from "@/components/event/EventLayout";
import { RecordShell, type RecordShellActions } from "@/components/records/RecordShell";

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
}: {
  title: ReactNode;
  titleField?: ReactNode;
  byline?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  body?: EventLayoutSlots;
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
    >
      {body && <EventLayout {...body} />}
    </RecordShell>
  );
}
