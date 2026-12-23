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
  guideHref,
  guideLabel,
  subtitle,
  backFallback,
  onBack,
  actions,
  panels,
  form,
  children,
}: {
  title: ReactNode;
  titleField?: ReactNode;
  guideHref?: string;
  guideLabel?: string;
  subtitle?: ReactNode;
  backFallback?: string;
  onBack?: () => void;
  actions?: RecordShellActions;
  panels?: ReactNode;
  form?: ComponentProps<"form">;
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
        guideHref={guideHref}
        guideLabel={guideLabel}
        subtitle={subtitle}
        stickyActions={actions?.pinned}
        headerSide={actions?.below ?? null}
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
