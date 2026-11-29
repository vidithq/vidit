"use client";

import { useState } from "react";

import {
  DETECTION_EMPTY,
  DETECTION_FILTERS,
  detectionItem,
  incompleteLabel,
} from "@/components/detections/detectionItem";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Item } from "@/components/ui/Item";
import { Overlay } from "@/components/ui/Overlay";
import { PageLoading } from "@/components/ui/PageShell";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LABEL_TEXT } from "@/components/ui/form-styles";
import type { DetectionReadiness } from "@/lib/eventMeta";
import { batchCompletionBlockers } from "@/lib/events";
import type { EventDetail } from "@/types";

export interface ReviewQueueProps {
  items: EventDetail[];
  currentId: string | null;
  /** `Detection n of m`, or `null` when the filtered list is empty. */
  position: string | null;
  readiness: DetectionReadiness;
  onReadinessChange: (value: DetectionReadiness) => void;
  readyTotal: number;
  incompleteTotal: number;
  loading: boolean;
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
  onSelect: (id: string) => void;
}

function ReviewQueueBody({
  items,
  currentId,
  readiness,
  onReadinessChange,
  readyTotal,
  incompleteTotal,
  loading,
  onSelect,
}: Pick<
  ReviewQueueProps,
  | "items"
  | "currentId"
  | "readiness"
  | "onReadinessChange"
  | "readyTotal"
  | "incompleteTotal"
  | "loading"
  | "onSelect"
>) {
  return (
    <div className="space-y-3">
      <p className="text-xs text-neutral-500">
        {readyTotal} ready · {incompleteTotal} incomplete
      </p>
      <SegmentedControl
        options={DETECTION_FILTERS}
        value={readiness}
        onChange={onReadinessChange}
        aria-label="Filter the queue"
      />
      {loading ? (
        <PageLoading variant="compact" />
      ) : items.length === 0 ? (
        <EmptyState variant="boxed">{DETECTION_EMPTY[readiness]}</EmptyState>
      ) : (
        <div className="-mx-1.5 max-h-[55dvh] space-y-1.5 overflow-y-auto px-1.5">
          {items.map((detection) => {
            const blockers = batchCompletionBlockers(detection);
            const ready = blockers.length === 0;
            return (
              <Item
                key={detection.id}
                variant="compact"
                {...detectionItem(detection)}
                analyst={null}
                badge={undefined}
                extra={[ready ? "Ready to review" : incompleteLabel(blockers)]}
                href={undefined}
                onSelect={() => onSelect(detection.id)}
                selected={detection.id === currentId}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Persistent sticky right rail for the detections review workspace (`lg` and up). */
export function ReviewQueueRail(props: ReviewQueueProps) {
  const { position, hasPrevious, hasNext, onPrevious, onNext } = props;
  return (
    <Card dense>
      <div className="flex items-center justify-between gap-2">
        <span className={LABEL_TEXT}>{position ?? "Queue"}</span>
        <FieldHelp concept="detection_queue_filter" />
      </div>
      <ReviewQueueBody {...props} />
      <div className="flex items-center justify-between gap-2 border-t border-neutral-800 pt-2">
        <Button action="previous" variant="ghost" onClick={onPrevious} disabled={!hasPrevious}>
          Previous
        </Button>
        <Button action="next" variant="ghost" onClick={onNext} disabled={!hasNext}>
          Next
        </Button>
      </div>
    </Card>
  );
}

/** Narrow-screen bar and bottom sheet for the detections review workspace (below `lg`). */
export function ReviewQueueSheetBar(props: ReviewQueueProps) {
  const [open, setOpen] = useState(false);
  const { position, hasPrevious, hasNext, onPrevious, onNext, onSelect } = props;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 lg:hidden">
      {position && <span className={LABEL_TEXT}>{position}</span>}
      <div className="flex flex-wrap items-center gap-1.5">
        <Button action="previous" variant="ghost" onClick={onPrevious} disabled={!hasPrevious}>
          Previous
        </Button>
        <Button action="skip" variant="secondary" onClick={onNext} disabled={!hasNext}>
          Skip
        </Button>
        <Button
          action="review"
          variant="secondary"
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        >
          Queue
        </Button>
      </div>
      {open && (
        <Overlay variant="sheet" label="Detection queue" onClose={() => setOpen(false)}>
          <div className="sticky -top-3 z-10 -mx-4 mb-2 flex items-center justify-between bg-neutral-900 px-4 py-2">
            <span className="inline-flex items-center gap-1.5">
              <span className={LABEL_TEXT}>Detection queue</span>
              <FieldHelp concept="detection_queue_filter" />
            </span>
            <Button
              action="accept"
              variant="primary"
              data-overlay-close=""
              onClick={() => setOpen(false)}
            >
              Done
            </Button>
          </div>
          <ReviewQueueBody
            {...props}
            onSelect={(id) => {
              onSelect(id);
              setOpen(false);
            }}
          />
        </Overlay>
      )}
    </div>
  );
}
