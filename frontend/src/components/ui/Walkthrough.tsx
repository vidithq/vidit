"use client";

import { useEffect, type ReactNode } from "react";
import Link from "next/link";
import { BookOpen } from "lucide-react";
import { Button } from "./Button";
import { TEXT_LINK } from "./styles";
import { cn } from "@/lib/cn";

export interface WalkthroughStep<Target extends string = string> {
  target: Target;
  title: string;
  body: string;
  /** Optional rich visual block rendered under the step prose (for example outcome pills). */
  extra?: ReactNode;
}

/** Dimmed, slightly blurred treatment for UI surfaces outside the active tutorial step. */
export const WALKTHROUGH_DIM_CLASS = "opacity-40 blur-[1.5px] transition-all duration-200";

/** Accent spotlight ring on the active section and subtle blur/dimming on non-active sections. */
export function walkthroughSpotlightClass(activeTarget: string | null, target: string): string {
  if (activeTarget === null) return "";
  return activeTarget === target
    ? "relative z-30 rounded-lg ring-2 ring-orange-500 ring-offset-4 ring-offset-neutral-950 transition-all duration-200"
    : WALKTHROUGH_DIM_CLASS;
}

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

/**
 * Floating interactive tutorial card shared across onboarding walkthroughs. Sits in a fixed
 * elevated overlay over the page so advancing steps never shifts the underlying layout while
 * non-targeted surfaces soften behind it. Supports Escape to dismiss and Left/Right arrows to step.
 */
export function WalkthroughCard<Target extends string>({
  steps,
  step,
  label,
  guideHref,
  guideLabel,
  onPrev,
  onNext,
  onDismiss,
  className,
}: {
  steps: readonly WalkthroughStep<Target>[];
  step: number;
  /** Accessible landmark name of the walkthrough region (e.g. "Assist walkthrough"). */
  label: string;
  guideHref: string;
  guideLabel: string;
  onPrev: () => void;
  onNext: () => void;
  onDismiss: () => void;
  className?: string;
}) {
  const current = steps[step];
  const isLast = step === steps.length - 1;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onDismiss();
        return;
      }
      if (isEditableElement(event.target)) return;
      if (event.key === "ArrowLeft" && step > 0) {
        event.preventDefault();
        onPrev();
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        if (isLast) onDismiss();
        else onNext();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [step, isLast, onPrev, onNext, onDismiss]);

  return (
    <section
      aria-label={label}
      // z scale: map panels 1000, this floating overlay 1050, mobile drawer scrim 1090, rail 1100.
      className={cn(
        "pointer-events-auto fixed bottom-5 left-1/2 z-1050 w-[min(29rem,calc(100vw-2rem))] -translate-x-1/2 rounded-xl border border-orange-500/70 bg-neutral-900/95 shadow-[0_24px_60px_rgba(0,0,0,0.85)] backdrop-blur-md sm:left-[calc(50%+1.75rem)]",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-t-[11px] border-b border-orange-500/25 bg-orange-500/15 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="flex size-6 items-center justify-center rounded-md bg-orange-500 text-white shadow-xs">
            <BookOpen size={13} strokeWidth={2.2} aria-hidden />
          </span>
          <span className="text-xs font-semibold uppercase tracking-wider text-orange-300">
            Interactive tutorial
          </span>
          <span className="text-xs text-neutral-400">
            Step {step + 1} of {steps.length}
          </span>
        </div>
        <Button variant="ghost" action="remove" onClick={onDismiss}>
          Skip tour
        </Button>
      </div>

      <div className="space-y-4 p-4">
        <div
          className="grid gap-1.5"
          style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }}
          aria-hidden
        >
          {steps.map((entry, idx) => (
            <span
              key={entry.target}
              className={cn(
                "h-1 rounded-full transition-colors",
                idx <= step ? "bg-orange-500" : "bg-neutral-700",
              )}
            />
          ))}
        </div>

        <div className="space-y-1">
          <h2 className="text-sm font-medium text-neutral-100">{current.title}</h2>
          <p className="text-[13px] leading-relaxed text-neutral-300">{current.body}</p>
        </div>

        {current.extra}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-800 pt-3">
          <Link href={guideHref} className={`text-xs ${TEXT_LINK}`}>
            {guideLabel}
          </Link>
          <div className="flex items-center gap-2">
            <Button variant="secondary" action="previous" disabled={step === 0} onClick={onPrev}>
              Back
            </Button>
            <Button
              variant="primary"
              action={isLast ? "accept" : "next"}
              onClick={isLast ? onDismiss : onNext}
            >
              {isLast ? "Done" : "Next"}
            </Button>
          </div>
        </div>
      </div>
    </section>
  );
}
