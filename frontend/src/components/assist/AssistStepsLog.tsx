"use client";

import { useId, useState } from "react";

import { Card } from "@/components/ui/Card";
import { ProgressSteps } from "@/components/ui/ProgressSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  ASSIST_PROGRESS_STEPS,
  assistActiveStepIndex,
  formatAssistDuration,
  isAssistRunActive,
  type AssistRunRead,
} from "@/lib/assist";

const INTERNAL_TELEMETRY_RE =
  /^(?:\d+\s+turn\(s\)(?:\s*,\s*\d+\s+tool\s+call\(s\))?|\d+\s+tool\s+call\(s\))$/i;

function formatStepDetail(detail: string): string | undefined {
  const trimmed = detail.trim();
  if (!trimmed || INTERNAL_TELEMETRY_RE.test(trimmed)) return undefined;
  const cleaned = trimmed.replace(/\b([a-z]+_[a-z_]+)\b/g, (token) =>
    token.replace(/_/g, " "),
  );
  return cleaned.length > 0 ? cleaned[0].toUpperCase() + cleaned.slice(1) : undefined;
}

/**
 * Live or completed step log for an assist run, rendered with the shared `ProgressSteps`
 * stepper. Displays structured provider steps when available and falls back to the 5-stage
 * progress list for coarse progress updates.
 */
export function AssistStepsLog({
  run,
  defaultOpen = true,
  collapsible = false,
}: {
  run: AssistRunRead;
  defaultOpen?: boolean;
  collapsible?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  const active = isAssistRunActive(run.status);
  const steps = run.steps ?? [];

  if (!active && steps.length === 0) {
    return null;
  }

  const title = active
    ? "Live analysis log"
    : steps.length > 0
      ? `Analysis log (${steps.length} steps)`
      : "Analysis log";

  const hasStructured = steps.length > 0;
  let progressSteps;
  let activeIndex: number;
  let failed = false;

  if (hasStructured) {
    const failedIdx = steps.findIndex((s) => s.status === "failed" || s.status === "cancelled");
    const runningIdx = steps.findIndex((s) => s.status === "running");
    const pendingIdx = steps.findIndex(
      (s) => s.status !== "completed" && s.status !== "skipped",
    );
    if (failedIdx >= 0) {
      activeIndex = failedIdx;
      failed = true;
    } else if (runningIdx >= 0) {
      activeIndex = runningIdx;
    } else if (pendingIdx >= 0) {
      activeIndex = pendingIdx;
    } else {
      activeIndex = steps.length;
    }
    progressSteps = steps.map((step) => {
      const rawDetail =
        step.detail && step.detail !== step.label
          ? step.detail
          : step.status === "running" && run.stage_detail && run.stage_detail !== step.label
            ? run.stage_detail
            : null;
      const skipped = step.status === "skipped";
      return {
        label: step.label,
        detail: rawDetail ? formatStepDetail(rawDetail) : undefined,
        keepDetail: true,
        spinner: step.status === "running",
        skipped,
        meta: skipped ? "Skipped" : (formatAssistDuration(step.duration_s) ?? undefined),
      };
    });
  } else {
    activeIndex = assistActiveStepIndex(run.stage, run.status, run.progress);
    failed = run.status === "failed";
    progressSteps = ASSIST_PROGRESS_STEPS.map((label, idx) => ({
      label,
      spinner: active && idx === activeIndex,
      detail: active && idx === activeIndex ? (run.stage_detail ?? undefined) : undefined,
    }));
  }

  const visible = !collapsible || open;

  return (
    <section>
      <SectionEyebrow
        title={title}
        margin={visible ? "md" : "none"}
        toggle={
          collapsible
            ? {
                open,
                onToggle: () => setOpen((prev) => !prev),
                controls: open ? bodyId : undefined,
              }
            : undefined
        }
      />

      {visible && (
        <div id={bodyId}>
          <Card dense>
            <ProgressSteps steps={progressSteps} active={activeIndex} failed={failed} />

            {active && (
              <p className="text-xs text-neutral-500">
                {run.status === "queued"
                  ? "Queued for analysis. Updates automatically."
                  : "Updates automatically."}
              </p>
            )}
          </Card>
        </div>
      )}
    </section>
  );
}
