import type { AriaRole, ElementType, ReactNode } from "react";

import { cn } from "@/lib/cn";
import { WARNING_CALLOUT } from "./styles";

type CalloutTone = "warning";

const TONE_CLASS: Record<CalloutTone, string> = {
  warning: WARNING_CALLOUT,
};

/**
 * Shared non-blocking callout surface: rounded container carrying semantic caution
 * styling without domain copy.
 */
export function Callout({
  as: Tag = "div",
  tone = "warning",
  role,
  className,
  children,
}: {
  as?: ElementType;
  tone?: CalloutTone;
  role?: AriaRole;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Tag role={role} className={cn("rounded-lg px-4 py-3 text-sm", TONE_CLASS[tone], className)}>
      {children}
    </Tag>
  );
}
