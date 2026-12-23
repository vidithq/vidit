"use client";

import Link from "next/link";
import { BookOpen } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { cn } from "@/lib/cn";

export type AssistTourTarget = "source" | "context" | "location" | "start";

interface AssistTourStep {
  target: AssistTourTarget;
  title: string;
  body: string;
  showOutcomes?: boolean;
}

export const ASSIST_TOUR_STEPS: readonly AssistTourStep[] = [
  {
    target: "source",
    title: "Add footage and pick the exact shots",
    body: "Paste a link from X, public Telegram, TikTok, or Facebook, or upload a photo or video. For multi-shot videos, drag across the shots showing the target place so Assist investigates one scene.",
  },
  {
    target: "context",
    title: "Share what you already know",
    body: "Add up to 3,000 characters of notes: approximate region, date, camera facing direction, or visible landmarks. Post text imported from a link lands here automatically.",
  },
  {
    target: "location",
    title: "Narrow the search or switch to Prove",
    body: "Draw a search circle or closed polygon to guide a Geolocate run, or drop a single point to switch into Prove mode and build a proof for candidate coordinates.",
  },
  {
    target: "start",
    title: "Start the public run and audit the outcome",
    body: "Every run is public as soon as it starts. Nothing publishes as a geolocation until you review the visual proof yourself.",
    showOutcomes: true,
  },
];

const OUTCOMES = [
  { label: "Place", tone: "accent" as const, note: "Verified pin and visual proof plate for your audit." },
  { label: "Area", tone: "neutral" as const, note: "Suggested search circle and ruled-out spots." },
  { label: "None", tone: "neutral" as const, note: "Retry with tighter clips or extra context." },
];

export function AssistWalkthroughCard({
  step,
  onPrev,
  onNext,
  onDismiss,
  pointer = "top-left",
}: {
  step: number;
  onPrev: () => void;
  onNext: () => void;
  onDismiss: () => void;
  /** Places the speech-bubble caret toward the highlighted section or top-right Start button. */
  pointer?: "top-left" | "top-right";
}) {
  const current = ASSIST_TOUR_STEPS[step];
  const isLast = step === ASSIST_TOUR_STEPS.length - 1;

  return (
    <section
      aria-label="Assist walkthrough"
      className="relative mt-4 rounded-xl border-2 border-orange-500/75 bg-neutral-800 shadow-2xl shadow-black/60"
    >
      {/* Speech-bubble caret matching the tinted header band in both dark and light themes. */}
      <span
        aria-hidden
        className={cn(
          "pointer-events-none absolute -top-2 size-3.5 rotate-45 overflow-hidden border-l-2 border-t-2 border-orange-500/75 bg-neutral-800",
          pointer === "top-right" ? "right-8" : "left-8",
        )}
      >
        <span className="block size-full bg-orange-500/15" />
      </span>

      {/* Distinct tutorial header band so the coachmark never blends into form cards. */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-t-[10px] border-b border-orange-500/30 bg-orange-500/15 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="flex size-6 items-center justify-center rounded-md bg-orange-500 text-white shadow-xs">
            <BookOpen size={13} strokeWidth={2.2} aria-hidden />
          </span>
          <span className="text-xs font-semibold uppercase tracking-wider text-orange-300">
            Interactive tutorial
          </span>
          <span className="text-xs text-neutral-400">
            Step {step + 1} of {ASSIST_TOUR_STEPS.length}
          </span>
        </div>
        <Button variant="ghost" action="remove" onClick={onDismiss}>
          Skip tour
        </Button>
      </div>

      <div className="space-y-4 p-4">
        {/* Four-segment progress bar */}
        <div className="grid grid-cols-4 gap-1.5" aria-hidden>
          {ASSIST_TOUR_STEPS.map((entry, idx) => (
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

        {current.showOutcomes && (
          <div className="grid gap-2 sm:grid-cols-3">
            {OUTCOMES.map(({ label, tone, note }) => (
              <div
                key={label}
                className="space-y-1 rounded-md border border-neutral-700 bg-neutral-900 p-2.5"
              >
                <Pill tone={tone}>{label}</Pill>
                <p className="text-xs leading-relaxed text-neutral-400">{note}</p>
              </div>
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-700/80 pt-3">
          <Link href="/guide/assist" className={`text-xs ${TEXT_LINK}`}>
            Read the full Assist guide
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
