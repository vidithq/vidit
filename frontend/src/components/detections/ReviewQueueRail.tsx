"use client";

import { useId, useRef, useState, useSyncExternalStore } from "react";

import {
  DETECTION_EMPTY,
  DETECTION_FILTERS,
  detectionItem,
  incompleteLabel,
} from "@/components/detections/detectionItem";
import { OriginInline } from "@/components/event/OriginBadge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Item } from "@/components/ui/Item";
import { Overlay } from "@/components/ui/Overlay";
import { PageLoading } from "@/components/ui/PageShell";
import { PopoverPanel } from "@/components/ui/Popover";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LABEL_TEXT } from "@/components/ui/form-styles";
import type { DetectionReadiness } from "@/lib/eventMeta";
import { batchCompletionBlockers } from "@/lib/events";
import type { EventDetail } from "@/types";

const PHONE_QUERY = "(max-width: 639px)";

function subscribePhone(onChange: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(PHONE_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

function isPhoneViewport(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia(PHONE_QUERY).matches
    : false;
}

export interface ReviewQueueProps {
  items: EventDetail[];
  currentId: string | null;
  /** `Draft n of m`, or `null` when the filtered list is empty. */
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
        fullWidth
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
                extra={[
                  detection.origin !== "manual" ? <OriginInline origin={detection.origin} /> : null,
                  ready ? "Ready to review" : incompleteLabel(blockers),
                ]}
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

/**
 * Compact top bar for the drafts review workspace at every viewport width. Steps through
 * drafts with Previous and Next, and opens the full queue list in a popover on `sm+` or a bottom
 * sheet below `sm`.
 */
export function ReviewQueueBar(props: ReviewQueueProps) {
  const {
    position,
    readyTotal,
    incompleteTotal,
    hasPrevious,
    hasNext,
    onPrevious,
    onNext,
    onSelect,
  } = props;

  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const isPhone = useSyncExternalStore(subscribePhone, isPhoneViewport, () => false);

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  };

  return (
    <Card
      as="nav"
      aria-label="Draft queue"
      dense
      className="flex flex-wrap items-center justify-between gap-2 space-y-0 px-3 py-2"
    >
      <Button action="previous" variant="ghost" onClick={onPrevious} disabled={!hasPrevious}>
        Previous
      </Button>

      <Button
        ref={triggerRef}
        action={open ? "less" : "more"}
        variant="secondary"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open && !isPhone ? panelId : undefined}
        onClick={() => setOpen((prev) => !prev)}
        className="max-w-full"
      >
        <span>{position ?? "Draft queue"}</span>
        <span className="font-normal opacity-75" aria-hidden="true">
          ·
        </span>
        <span className="font-normal opacity-80">
          {readyTotal} ready · {incompleteTotal} incomplete
        </span>
      </Button>

      <Button action="next" variant="ghost" onClick={onNext} disabled={!hasNext}>
        Next
      </Button>

      {open &&
        (isPhone ? (
          <Overlay variant="sheet" label="Draft queue" onClose={() => close(false)}>
            <div className="sticky -top-3 z-10 -mx-4 mb-2 flex items-center justify-between bg-neutral-900 px-4 py-2">
              <span className="inline-flex items-center gap-1.5">
                <span className={LABEL_TEXT}>Draft queue</span>
                <FieldHelp concept="detection_queue_filter" />
              </span>
              <Button
                action="accept"
                variant="primary"
                data-overlay-close=""
                onClick={() => close(false)}
              >
                Done
              </Button>
            </div>
            <ReviewQueueBody
              {...props}
              onSelect={(id) => {
                onSelect(id);
                close(false);
              }}
            />
          </Overlay>
        ) : (
          <PopoverPanel
            id={panelId}
            label="Draft queue"
            anchorRef={triggerRef}
            onClose={close}
            align="start"
            wide
            className="w-[min(24rem,calc(100vw-2rem))] space-y-3 p-3"
          >
            <div className="flex items-center justify-between gap-2">
              <span className={LABEL_TEXT}>Draft queue</span>
              <FieldHelp concept="detection_queue_filter" />
            </div>
            <ReviewQueueBody
              {...props}
              onSelect={(id) => {
                onSelect(id);
                close(true);
              }}
            />
          </PopoverPanel>
        ))}
    </Card>
  );
}
