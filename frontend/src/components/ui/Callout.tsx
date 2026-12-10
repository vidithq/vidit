import type { AriaRole, ElementType, ReactNode } from "react";

import { cn } from "@/lib/cn";
import { WARNING_CALLOUT } from "./styles";

/**
 * Shared non-blocking callout surface: rounded container carrying semantic caution
 * styling without domain copy.
 */
export function Callout({
  as: Tag = "div",
  role,
  className,
  children,
}: {
  as?: ElementType;
  role?: AriaRole;
  className?: string;
  children: ReactNode;
}) {
  return (
    <Tag role={role} className={cn("rounded-lg px-4 py-3 text-sm", WARNING_CALLOUT, className)}>
      {children}
    </Tag>
  );
}
