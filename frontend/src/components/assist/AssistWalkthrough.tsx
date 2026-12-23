"use client";

import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";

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
}: {
  step: number;
  onPrev: () => void;
  onNext: () => void;
  onDismiss: () => void;
}) {
  const current = ASSIST_TOUR_STEPS[step];
  const isLast = step === ASSIST_TOUR_STEPS.length - 1;

  return (
    <Card
      as="section"
      dense
      aria-label="Assist walkthrough"
      className="border-orange-500/50 bg-neutral-900 shadow-lg"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Pill tone="accent">
          Step {step + 1} of {ASSIST_TOUR_STEPS.length}
        </Pill>
        <Button variant="ghost" action="remove" onClick={onDismiss}>
          Skip tour
        </Button>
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
              className="rounded-md border border-neutral-800 bg-neutral-950 p-2.5 space-y-1"
            >
              <Pill tone={tone}>{label}</Pill>
              <p className="text-xs leading-relaxed text-neutral-400">{note}</p>
            </div>
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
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
    </Card>
  );
}
