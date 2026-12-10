"use client";

import { useState, type ReactNode } from "react";
import { Button, type ButtonAction } from "@/components/ui/Button";
import { CountBadge } from "@/components/ui/CountBadge";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { PopoverPanel } from "@/components/ui/Popover";
import { ACCENT_SURFACE, ARMED_RING } from "@/components/ui/styles";
import { ARM_MS, useConfirmAction } from "@/hooks/useConfirmAction";
import { cn } from "@/lib/cn";
import type { ReadableError } from "@/lib/errors";
import { missingSummary } from "@/lib/eventMeta";
import type { Concept } from "@/lib/fieldHelp";

const ARMED_LABEL = "Confirm";

export const PUBLISH_CONFIRM =
  "Click again to publish. The geolocation becomes public at version 1; later changes become versions.";

export const PUBLISHING_LABEL = "Publishing…";

export function usePublishAction({
  check,
  write,
  confirm,
  ask = false,
  askState,
}: {
  check: () => boolean;
  write: () => void;
  confirm?: string;
  ask?: boolean;
  askState?: [boolean, (next: boolean) => void];
}) {
  const { armed, trigger, cancel, controlRef } = useConfirmAction(write, {
    timeoutMs: ARM_MS,
    dismissOnOutside: true,
  });
  const internalAsk = useState(false);
  const [asking, setAsking] = askState ?? internalAsk;
  const attempt = () => {
    if (!check()) {
      cancel();
      setAsking(false);
      return;
    }
    if (ask) setAsking(true);
    else if (confirm) trigger();
    else write();
  };
  return {
    attempt,
    armed: confirm !== undefined && armed,
    controlRef,
    confirm,
    asking,
    confirmAsk: () => {
      setAsking(false);
      write();
    },
    cancelAsk: (restoreFocus: boolean) => {
      setAsking(false);
      if (restoreFocus) controlRef.current?.focus();
    },
  };
}

export type PublishAction = ReturnType<typeof usePublishAction>;

export function PublishActions({
  action,
  label,
  busyLabel = PUBLISHING_LABEL,
  busy,
  icon = "publish",
  missing = [],
  form,
  ask,
  help,
  trailing,
  error,
  disabled = busy,
}: {
  action: PublishAction;
  label: string;
  busyLabel?: string;
  busy: boolean;
  icon?: ButtonAction;
  missing?: readonly { key?: string; label: string }[];
  form?: string;
  ask?: { label: string; content: ReactNode };
  help?: Concept;
  trailing?: ReactNode;
  error?: ReadableError | string | null;
  disabled?: boolean;
}) {
  const shownLabel = busy ? busyLabel : action.armed ? ARMED_LABEL : label;
  const asking = ask !== undefined && action.asking;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <CountBadge count={missing.length} label={missingSummary(missing)}>
          {(describedBy) => (
            <>
              <Button
                action={icon}
                ref={action.controlRef}
                type={form ? "submit" : "button"}
                form={form}
                onClick={form ? undefined : action.attempt}
                variant="primary"
                disabled={disabled}
                aria-label={shownLabel}
                aria-describedby={describedBy}
                aria-haspopup={ask ? "dialog" : undefined}
                aria-expanded={ask ? asking : undefined}
                className={cn(
                  "shrink-0 whitespace-nowrap",
                  missing.length > 0 && "opacity-60",
                  action.armed && ARMED_RING,
                  asking && ACCENT_SURFACE,
                )}
              >
                {/* Both labels share one grid cell so arming never resizes the button. */}
                <span aria-hidden className="grid">
                  <span className="invisible col-start-1 row-start-1">{label}</span>
                  {action.confirm && (
                    <span className="invisible col-start-1 row-start-1">{ARMED_LABEL}</span>
                  )}
                  <span className="col-start-1 row-start-1">{shownLabel}</span>
                </span>
              </Button>
              {asking && (
                <PopoverPanel
                  label={ask.label}
                  anchorRef={action.controlRef}
                  onClose={action.cancelAsk}
                  align="end"
                >
                  {ask.content}
                </PopoverPanel>
              )}
            </>
          )}
        </CountBadge>
        {help && (
          <span className={cn("flex", !trailing && "max-sm:pr-2")}>
            <FieldHelp concept={help} />
          </span>
        )}
        {trailing}
        <span className="sr-only" role="status" aria-live="polite">
          {action.armed ? (action.confirm ?? "") : ""}
        </span>
      </div>
      {error && <ErrorNotice error={error} />}
    </div>
  );
}
