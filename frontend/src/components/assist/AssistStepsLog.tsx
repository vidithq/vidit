"use client";

import { useEffect, useId, useState } from "react";

import { Card } from "@/components/ui/Card";
import { ProgressSteps } from "@/components/ui/ProgressSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  assistActiveStepIndex,
  assistProgressSteps,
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

function liveElapsedSeconds(startedAt: string | null | undefined, nowMs: number): number | null {
  if (!startedAt) return null;
  const startedMs = Date.parse(startedAt);
  if (!Number.isFinite(startedMs)) return null;
  return Math.max(0, (nowMs - startedMs) / 1000);
}

/**
 * Live or completed step log for an assist run, rendered with the shared `ProgressSteps`
 * stepper. Displays structured provider steps when available and falls back to the 4-stage
 * progress list before the first provider step sync arrives.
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
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const bodyId = useId();
  const active = isAssistRunActive(run.status);
  const steps = run.steps ?? [];

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);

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
  let cancelled = false;

  if (hasStructured) {
    // A run cancelled or failed without a final provider sync keeps its last step as running.
    const stoppedIdx = steps.findIndex(
      (s) =>
        s.status === "failed" || s.status === "cancelled" || (!active && s.status === "running"),
    );
    const runningIdx = steps.findIndex((s) => s.status === "running");
    const pendingIdx = steps.findIndex(
      (s) => s.status !== "completed" && s.status !== "skipped",
    );
    if (stoppedIdx >= 0) {
      activeIndex = stoppedIdx;
      cancelled = steps[stoppedIdx].status === "cancelled" || run.status === "cancelled";
      failed = !cancelled;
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
          : active && step.status === "running" && run.stage_detail && run.stage_detail !== step.label
            ? run.stage_detail
            : null;
      const skipped = step.status === "skipped";
      const durationSec =
        step.duration_s !== null && step.duration_s !== undefined
          ? step.duration_s
          : active && step.status === "running"
            ? liveElapsedSeconds(step.started_at, nowMs)
            : null;
      return {
        label: step.label,
        detail: rawDetail ? formatStepDetail(rawDetail) : undefined,
        keepDetail: true,
        spinner: active && step.status === "running",
        skipped,
        meta: skipped ? "Skipped" : (formatAssistDuration(durationSec) ?? undefined),
      };
    });
  } else {
    activeIndex = assistActiveStepIndex(run.stage, run.status, run.progress);
    failed = run.status === "failed";
    const fallbackElapsed = active
      ? formatAssistDuration(liveElapsedSeconds(run.started_at ?? run.created_at, nowMs))
      : null;
    progressSteps = assistProgressSteps(run.mode).map((label, idx) => ({
      label,
      spinner: active && idx === activeIndex,
      detail: active && idx === activeIndex ? (run.stage_detail ?? undefined) : undefined,
      meta: active && idx === activeIndex ? (fallbackElapsed ?? undefined) : undefined,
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
            <ProgressSteps
              steps={progressSteps}
              active={activeIndex}
              failed={failed}
              cancelled={cancelled}
            />
          </Card>
        </div>
      )}
    </section>
  );
}
