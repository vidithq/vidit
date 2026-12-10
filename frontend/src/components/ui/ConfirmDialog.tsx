"use client";

import type { ReactNode } from "react";

import { cn } from "@/lib/cn";
import { Button, type ButtonAction } from "./Button";
import { Dialog } from "./Dialog";
import { ErrorNotice } from "./ErrorNotice";
import type { ReadableError } from "@/lib/errors";

/**
 * A confirmation step before a final action: a centred dialog over the blurred page that says what
 * the action does, then **Cancel** and the confirm button. **Cancel** takes the initial focus, so
 * Enter on open sends nothing; **Cancel**, Escape and a click on the backdrop close it.
 *
 * The caller owns the open state and the request: `onConfirm` runs it, `busy` holds the buttons
 * while it is in flight, and `error` prints its refusal inside the dialog. `confirmDisabled` holds
 * the confirm button while an input the dialog carries is incomplete. `tone="danger"` paints the
 * border and the confirm red, for an action that deletes, removes or closes something.
 */
export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  confirmAction,
  busyLabel,
  busy = false,
  confirmDisabled = false,
  error = null,
  tone = "accent",
  className,
  onConfirm,
  onCancel,
}: {
  title: string;
  /** What the action does and what cannot be undone. */
  children: ReactNode;
  confirmLabel: ReactNode;
  /** The action `confirmLabel` names, whose icon leads it. */
  confirmAction: ButtonAction;
  /** The confirm button's text while `busy`. */
  busyLabel?: ReactNode;
  busy?: boolean;
  confirmDisabled?: boolean;
  error?: ReadableError | string | null;
  tone?: "accent" | "danger";
  className?: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Dialog
      title={title}
      onClose={busy ? () => {} : onCancel}
      tone={tone}
      showClose={false}
      className={cn("space-y-3", className)}
    >
      <div className="space-y-2 text-neutral-400">{children}</div>
      {error && <ErrorNotice error={error} />}
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          action="cancel"
          variant="ghost"
          data-overlay-close=""
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </Button>
        <Button
          action={confirmAction}
          variant={tone === "danger" ? "danger" : "primary"}
          onClick={onConfirm}
          disabled={busy || confirmDisabled}
        >
          {busy && busyLabel ? busyLabel : confirmLabel}
        </Button>
      </div>
    </Dialog>
  );
}
