"use client";

import type { ComponentProps, ReactNode } from "react";

import { PageShell } from "@/components/ui/PageShell";
import { cn } from "@/lib/cn";

export interface RecordShellActions {
  /** The row of buttons (or a form's writes and banners), pinned on scroll. */
  pinned: ReactNode;
  /** Under the row, not pinned (approvals, hidden form announcer). */
  below?: ReactNode;
}

/**
 * Shared record shell wrapping `PageShell`: hoists `<title>{title} on Vidit</title>` when
 * `titleField` hides the on-page title and optionally wraps `children` in a `<form className="contents">`.
 */
export function RecordShell({
  title,
  titleField,
  subtitle,
  backFallback,
  onBack,
  actions,
  panels,
  form,
  rail,
  railLabel,
  narrowRail,
  children,
}: {
  title: ReactNode;
  titleField?: ReactNode;
  subtitle?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  form?: ComponentProps<"form">;
  rail?: ReactNode;
  railLabel?: string;
  narrowRail?: ComponentProps<typeof PageShell>["narrowRail"];
  children?: ReactNode;
}) {
  return (
    <>
      {titleField && typeof title === "string" && <title>{`${title} on Vidit`}</title>}
      <PageShell
        back
        backFallback={backFallback}
        onBack={onBack}
        title={title}
        titleField={titleField}
        subtitle={subtitle}
        stickyActions={actions?.pinned}
        headerSide={actions?.below ?? null}
        rail={rail}
        railLabel={railLabel}
        narrowRail={narrowRail}
      >
        {panels}
        {children &&
          (form ? (
            <form {...form} className={cn("contents", form.className)}>
              {children}
            </form>
          ) : (
            children
          ))}
      </PageShell>
    </>
  );
}
