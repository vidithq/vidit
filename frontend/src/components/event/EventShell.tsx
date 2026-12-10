"use client";

import type { ComponentProps, ReactNode } from "react";

import { EventLayout, type EventLayoutSlots } from "@/components/event/EventLayout";
import { RecordShell, type RecordShellActions } from "@/components/records/RecordShell";

export function EventShell({
  title,
  titleField,
  byline,
  backFallback,
  onBack,
  actions,
  panels,
  form,
  body,
}: {
  title: ReactNode;
  titleField?: ReactNode;
  byline?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  form?: ComponentProps<"form">;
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
      form={form}
    >
      {body && <EventLayout {...body} />}
    </RecordShell>
  );
}
