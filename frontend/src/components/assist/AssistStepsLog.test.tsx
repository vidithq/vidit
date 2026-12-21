import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AssistRunRead } from "@/lib/assist";
import { AssistStepsLog } from "./AssistStepsLog";

function makeRun(overrides: Partial<AssistRunRead>): AssistRunRead {
  return {
    id: "run-1",
    mode: "geolocate",
    has_unverified_location: false,
    status: "running",
    outcome: null,
    title: null,
    stage: "verify",
    stage_detail: "Comparing footage with reference imagery",
    progress: 0.65,
    source_kind: "link",
    source_id: null,
    source_url: "https://x.com/user/status/123",
    source_posted_at: null,
    source_media: [],
    thumbnail_url: null,
    context: null,
    search_area: null,
    target_lat: null,
    target_lng: null,
    result_summary: null,
    proof_image_url: null,
    has_osa_archive: false,
    can_cancel: true,
    steps: [],
    metrics: null,
    error_message: null,
    duration_s: null,
    created_at: "2026-12-17T12:00:00Z",
    started_at: "2026-12-17T12:00:01Z",
    finished_at: null,
    author: { username: "analyst", avatar_url: null },
    published_event_id: null,
    ...overrides,
  };
}

describe("AssistStepsLog", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders pre-declared pending steps, ticks live duration, and omits auto-update text", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-17T12:00:12Z"));

    render(
      <AssistStepsLog
        run={makeRun({
          status: "running",
          steps: [
            {
              id: "prepare_media",
              stage: "prepare",
              label: "Prepare media",
              status: "completed",
              started_at: "2026-12-17T12:00:01Z",
              duration_s: 0.6,
              detail: "Prepared 2 selected shot(s)",
              metrics: { shots: 2 },
            },
            {
              id: "geolocate",
              stage: "verify",
              label: "Geolocate footage",
              status: "running",
              started_at: "2026-12-17T12:00:02Z",
              detail: "Comparing footage with reference imagery",
              metrics: {},
            },
            {
              id: "compose_proof",
              stage: "prove",
              label: "Compose visual proof",
              status: "pending",
              detail: null,
              metrics: {},
            },
            {
              id: "package_result",
              stage: "package",
              label: "Package result",
              status: "pending",
              detail: null,
              metrics: {},
            },
          ],
        })}
      />,
    );

    expect(screen.getByText("Prepare media")).toBeInTheDocument();
    expect(screen.getByText("Prepared 2 selected shot(s)")).toBeInTheDocument();
    expect(screen.getByText("Geolocate footage")).toBeInTheDocument();
    expect(screen.getByText("Comparing footage with reference imagery")).toBeInTheDocument();
    expect(screen.getByText("Compose visual proof")).toBeInTheDocument();
    expect(screen.getByText("Package result")).toBeInTheDocument();
    expect(screen.getByText("10s")).toBeInTheDocument();
    expect(screen.queryByText(/Updates automatically/i)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Step 2 of 4: Geolocate footage");

    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(screen.getByText("14s")).toBeInTheDocument();
  });

  it("treats skipped steps as settled when subsequent packaging completes", () => {
    render(
      <AssistStepsLog
        run={makeRun({
          status: "succeeded",
          outcome: "area",
          can_cancel: false,
          steps: [
            {
              id: "prepare_media",
              stage: "prepare",
              label: "Prepare media",
              status: "completed",
              duration_s: 0.4,
              detail: "Source media ready",
              metrics: {},
            },
            {
              id: "geolocate",
              stage: "verify",
              label: "Geolocate footage",
              status: "completed",
              duration_s: 42.0,
              detail: "General area estimated",
              metrics: {},
            },
            {
              id: "compose_proof",
              stage: "prove",
              label: "Compose visual proof",
              status: "skipped",
              duration_s: 0,
              detail: "Skipped (no pinpoint location)",
              metrics: {},
            },
            {
              id: "package_result",
              stage: "package",
              label: "Package result",
              status: "completed",
              duration_s: 0.1,
              detail: "Result packaged",
              metrics: {},
            },
          ],
        })}
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("All steps complete");
    expect(screen.getByText("Skipped")).toBeInTheDocument();
    expect(screen.getByText("Skipped (no pinpoint location)")).toBeInTheDocument();
    expect(screen.getByText("Result packaged")).toBeInTheDocument();
  });

  it("settles a step left running by a cancelled run", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-17T12:20:00Z"));

    render(
      <AssistStepsLog
        run={makeRun({
          status: "cancelled",
          can_cancel: false,
          steps: [
            {
              id: "prepare_media",
              stage: "prepare",
              label: "Prepare media",
              status: "completed",
              duration_s: 13,
              detail: "Prepared 1 selected shot(s)",
              metrics: {},
            },
            {
              id: "geolocate",
              stage: "verify",
              label: "Geolocate footage",
              status: "running",
              started_at: "2026-12-17T12:00:02Z",
              detail: "Inspecting video frames",
              metrics: {},
            },
            {
              id: "package_result",
              stage: "package",
              label: "Package result",
              status: "pending",
              detail: null,
              metrics: {},
            },
          ],
        })}
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Geolocate footage cancelled");
    expect(screen.getByText(", cancelled")).toBeInTheDocument();
    expect(screen.queryByText(", in progress")).not.toBeInTheDocument();
    expect(screen.queryByText(/19m/)).not.toBeInTheDocument();
  });
});
