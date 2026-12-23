"use client";

import type { ComponentProps, ReactNode } from "react";

import {
  EventLayout,
  type EventLayoutSlots,
  type EventLayoutSpotlight,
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
  spotlight,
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
  spotlight?: EventLayoutSpotlight;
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
      {body && <EventLayout {...body} spotlight={spotlight} />}
    </RecordShell>
  );
}
