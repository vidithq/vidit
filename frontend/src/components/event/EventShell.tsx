"use client";

import type { ComponentProps, ReactNode } from "react";

import {
  EventLayout,
  type EventLayoutSlots,
  type EventTourTarget,
} from "@/components/event/EventLayout";
import { RecordShell, type RecordShellActions } from "@/components/records/RecordShell";

export function EventShell({
  title,
  titleField,
  guideHref,
  guideLabel,
  byline,
  backFallback,
  onBack,
  actions,
  panels,
  form,
  body,
  activeTourTarget,
}: {
  title: ReactNode;
  titleField?: ReactNode;
  guideHref?: string;
  guideLabel?: string;
  byline?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  form?: ComponentProps<"form">;
  body?: EventLayoutSlots;
  activeTourTarget?: EventTourTarget | null;
}) {
  return (
    <RecordShell
      title={title}
      titleField={titleField}
      guideHref={guideHref}
      guideLabel={guideLabel}
      subtitle={byline}
      backFallback={backFallback}
      onBack={onBack}
      actions={actions}
      panels={panels}
      form={form}
    >
      {body && <EventLayout {...body} activeTourTarget={activeTourTarget} />}
    </RecordShell>
  );
}
