"use client";

import type { ComponentPropsWithRef, ReactNode } from "react";
import { createPortal } from "react-dom";

import { cn } from "@/lib/cn";
import { PORTAL_Z, TOOLTIP_SURFACE } from "./styles";

/** Shared portaled bubble for `usePinnedPopover` hints (`<Tooltip>` and `<FieldHelp>`). */
export function FloatingHint({
  className,
  children,
  ...props
}: ComponentPropsWithRef<"span"> & { children: ReactNode }) {
  return createPortal(
    <span
      {...props}
      className={cn("w-max rounded-md", PORTAL_Z.floating, TOOLTIP_SURFACE, className)}
    >
      {children}
    </span>,
    document.body,
  );
}
