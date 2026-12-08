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

export const REQUEST_CONFIRM =
  "Click again to publish. The request becomes public, open for anyone to geolocate.";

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

interface PublishButton {
  action: PublishAction;
  label: string;
  busyLabel: string;
  busy: boolean;
  variant: "primary" | "secondary";
  icon: ButtonAction;
  missing?: readonly { key?: string; label: string }[];
  form?: string;
  ask?: { label: string; content: ReactNode };
}

type ButtonWrite = Pick<PublishButton, "action" | "busy" | "missing">;

export function publishEventButton(
  { action, busy, missing }: ButtonWrite,
  label: string,
): PublishButton {
  return {
    action,
    busy,
    missing,
    label,
    busyLabel: PUBLISHING_LABEL,
    variant: "primary",
    icon: "publish",
  };
}

export function requestWriteButton(
  { action, busy, missing }: ButtonWrite,
  label: string,
): PublishButton {
  return {
    action,
    busy,
    missing,
    label,
    busyLabel: PUBLISHING_LABEL,
    variant: "secondary",
    icon: "publish",
  };
}

export function PublishActions({
  buttons,
  help,
  helpFromSm = false,
  beforeButtons,
  trailing,
  error,
  disabled,
}: {
  buttons: PublishButton[];
  help?: Concept;
  helpFromSm?: boolean;
  beforeButtons?: ReactNode;
  trailing?: ReactNode;
  error?: ReadableError | string | null;
  disabled: boolean;
}) {
  const armed = buttons.find((b) => b.action.armed);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-end gap-2">
        {beforeButtons}
        {buttons.map((b) => {
          const missing = b.missing ?? [];
          const label = b.busy ? b.busyLabel : b.action.armed ? ARMED_LABEL : b.label;
          const asking = b.ask !== undefined && b.action.asking;
          return (
            <CountBadge key={b.label} count={missing.length} label={missingSummary(missing)}>
              {(describedBy) => (
                <>
                  <Button
                    action={b.icon}
                    ref={b.action.controlRef}
                    type={b.form ? "submit" : "button"}
                    form={b.form}
                    onClick={b.form ? undefined : b.action.attempt}
                    variant={b.variant}
                    disabled={disabled}
                    aria-label={label}
                    aria-describedby={describedBy}
                    aria-haspopup={b.ask ? "dialog" : undefined}
                    aria-expanded={b.ask ? asking : undefined}
                    className={cn(
                      "shrink-0 whitespace-nowrap",
                      missing.length > 0 && "opacity-60",
                      b.action.armed && ARMED_RING,
                      asking && ACCENT_SURFACE,
                    )}
                  >
                    {/* Both labels share one grid cell so arming never resizes the button. */}
                    <span aria-hidden className="grid">
                      <span className="invisible col-start-1 row-start-1">{b.label}</span>
                      {b.action.confirm && (
                        <span className="invisible col-start-1 row-start-1">{ARMED_LABEL}</span>
                      )}
                      <span className="col-start-1 row-start-1">{label}</span>
                    </span>
                  </Button>
                  {asking && (
                    <PopoverPanel
                      label={b.ask!.label}
                      anchorRef={b.action.controlRef}
                      onClose={b.action.cancelAsk}
                      align="end"
                    >
                      {b.ask!.content}
                    </PopoverPanel>
                  )}
                </>
              )}
            </CountBadge>
          );
        })}
        {help && (
          <span className={cn("flex", helpFromSm && "max-sm:hidden", !trailing && "max-sm:pr-2")}>
            <FieldHelp concept={help} />
          </span>
        )}
        {trailing}
        <span className="sr-only" role="status" aria-live="polite">
          {armed?.action.confirm ?? ""}
        </span>
      </div>
      {error && <ErrorNotice error={error} />}
    </div>
  );
}
