import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import type { AssistStats } from "@/lib/admin";
import { AdminAssistTab } from "./AdminAssistTab";

const SAMPLE_STATS: AssistStats = {
  enabled: true,
  allowed_usernames: ["analyst"],
  daily_geolocate_limit: 2,
  daily_prove_limit: 10,
  monthly_budget_usd: 300,
  budget_exhausted: false,
  active_runs: 1,
  today_geolocate_runs: 2,
  today_prove_runs: 3,
  today_spend_usd: 2.65,
  month_total_runs: 12,
  month_geolocate_runs: 8,
  month_prove_runs: 4,
  month_place_runs: 6,
  month_area_runs: 3,
  month_multiple_locations_runs: 0,
  month_none_runs: 1,
  month_failed_runs: 2,
  month_cancelled_runs: 0,
  month_spend_usd: 11.4,
  month_avg_cost_usd: 0.95,
  month_projected_spend_usd: 42.5,
  window_days: 30,
  period_total_runs: 12,
  period_geolocate_runs: 8,
  period_prove_runs: 4,
  period_place_runs: 6,
  period_area_runs: 3,
  period_multiple_locations_runs: 0,
  period_none_runs: 1,
  period_failed_runs: 2,
  period_cancelled_runs: 0,
  period_published_runs: 4,
  period_spend_usd: 11.4,
  period_avg_cost_usd: 0.95,
  period_cost_per_place_usd: 1.9,
  period_place_avg_cost_usd: 0.85,
  period_avg_duration_s: 64.0,
  period_median_duration_s: 58.0,
  period_p90_duration_s: 112.0,
  period_place_rate: 0.5,
  period_failure_rate: 0.1667,
  prev_period_total_runs: 10,
  prev_period_spend_usd: 12.0,
  prev_period_avg_cost_usd: 1.2,
  prev_period_cost_per_place_usd: 2.4,
  prev_period_median_duration_s: 72.0,
  prev_period_place_rate: 0.4,
  prev_period_failure_rate: 0.2,
  daily_series: [
    {
      date: "2026-12-16",
      total_runs: 5,
      place_runs: 3,
      area_runs: 1,
      multiple_locations_runs: 0,
      none_runs: 0,
      failed_runs: 1,
      cancelled_runs: 0,
      spend_usd: 4.8,
      avg_cost_usd: 0.96,
      avg_duration_s: 62.0,
    },
    {
      date: "2026-12-17",
      total_runs: 7,
      place_runs: 3,
      area_runs: 2,
      multiple_locations_runs: 0,
      none_runs: 1,
      failed_runs: 1,
      cancelled_runs: 0,
      spend_usd: 6.6,
      avg_cost_usd: 0.94,
      avg_duration_s: 54.0,
    },
  ],
  top_analysts: [
    {
      username: "analyst",
      run_count: 9,
      geolocate_runs: 6,
      prove_runs: 3,
      place_runs: 5,
      failed_runs: 1,
      published_runs: 4,
      spend_usd: 8.55,
      avg_duration_s: 59.0,
    },
  ],
  by_source_kind: [
    { key: "link", count: 9 },
    { key: "upload", count: 3 },
  ],
  top_errors: [
    {
      message: "Run timed out before completing.",
      count: 2,
      last_seen_at: "2026-12-17T09:00:00Z",
    },
  ],
  recent_runs: [],
};

beforeEach(() => {
  apiFetchPage.mockResolvedValue({
    items: [
      {
        id: "run-1",
        mode: "geolocate",
        status: "succeeded",
        outcome: "place",
        source_kind: "link",
        title: "Pokrovsk rail siding",
        author_username: "analyst",
        cost_usd: 1.14,
        duration_s: 59,
        published_event_id: "evt-1",
        published_event_status: "geolocated",
        error_message: null,
        created_at: "2026-12-17T09:00:00Z",
      },
      {
        id: "run-2",
        mode: "geolocate",
        status: "succeeded",
        outcome: "place",
        source_kind: "link",
        title: "Avdiivka depot",
        author_username: "analyst",
        cost_usd: 0.85,
        duration_s: 45,
        published_event_id: "evt-2",
        published_event_status: "draft",
        error_message: null,
        created_at: "2026-12-17T08:00:00Z",
      },
    ],
    nextCursor: null,
  });
});

describe("<AdminAssistTab>", () => {
  it("renders spend, performance trends, top analysts, errors, and runs table", async () => {
    render(<AdminAssistTab stats={SAMPLE_STATS} error={null} windowDays={30} />);

    expect(screen.getByText("Geolocation assist")).toBeInTheDocument();
    expect(screen.getAllByText("$11.40").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Projected month-end: $42.50")).toBeInTheDocument();
    expect(screen.getAllByText("$0.95").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("$1.90")).toBeInTheDocument();
    expect(screen.getByText("Place run avg: $0.85")).toBeInTheDocument();
    expect(screen.getAllByText("-21% vs prev").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("58s").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("-19% vs prev")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("Allowlist (1)")).toBeInTheDocument();
    expect(screen.getByText("Run timed out before completing.")).toBeInTheDocument();
    expect(screen.getByText("$8.55")).toBeInTheDocument();

    expect(await screen.findByRole("link", { name: "Pokrovsk rail siding" })).toHaveAttribute(
      "href",
      "/assist/run-1",
    );
    expect(screen.getByRole("link", { name: "Published" })).toHaveAttribute(
      "href",
      "/events/evt-1",
    );
    expect(screen.getByRole("link", { name: "Draft" })).toHaveAttribute("href", "/events/evt-2");
  });

  it("hides period deltas on tiny baselines and formats 24h hourly buckets", () => {
    render(
      <AdminAssistTab
        stats={{
          ...SAMPLE_STATS,
          window_days: 1,
          prev_period_total_runs: 1,
          daily_series: [
            {
              date: "2026-12-17T08:00:00Z",
              total_runs: 2,
              place_runs: 1,
              area_runs: 1,
              multiple_locations_runs: 0,
              none_runs: 0,
              failed_runs: 0,
              cancelled_runs: 0,
              spend_usd: 1.8,
              avg_cost_usd: 0.9,
              avg_duration_s: 55.0,
            },
            {
              date: "2026-12-17T09:00:00Z",
              total_runs: 1,
              place_runs: 1,
              area_runs: 0,
              multiple_locations_runs: 0,
              none_runs: 0,
              failed_runs: 0,
              cancelled_runs: 0,
              spend_usd: 0.9,
              avg_cost_usd: 0.9,
              avg_duration_s: 50.0,
            },
          ],
        }}
        error={null}
        windowDays={1}
      />,
    );

    expect(screen.getByText("Spend (24h)")).toBeInTheDocument();
    expect(screen.getByText("Avg cost / located (24h)")).toBeInTheDocument();
    expect(screen.getByText("Peak: 2/hr")).toBeInTheDocument();
    expect(screen.queryByText(/vs prev/)).not.toBeInTheDocument();
  });

  it("loads the next page of assist runs with &cursor= on Show more", async () => {
    apiFetchPage.mockReset();
    apiFetchPage
      .mockResolvedValueOnce({
        items: [
          {
            id: "run-1",
            mode: "geolocate",
            status: "succeeded",
            outcome: "place",
            source_kind: "link",
            title: "Page one run",
            author_username: "analyst",
            cost_usd: 1.0,
            duration_s: 50,
            published_event_id: null,
            published_event_status: null,
            error_message: null,
            created_at: "2026-12-17T09:00:00Z",
          },
        ],
        nextCursor: "cur-2",
      })
      .mockResolvedValueOnce({
        items: [
          {
            id: "run-2",
            mode: "prove",
            status: "succeeded",
            outcome: "place",
            source_kind: "link",
            title: "Page two run",
            author_username: "analyst",
            cost_usd: 0.5,
            duration_s: 20,
            published_event_id: null,
            published_event_status: null,
            error_message: null,
            created_at: "2026-12-17T08:00:00Z",
          },
        ],
        nextCursor: null,
      });

    render(<AdminAssistTab stats={SAMPLE_STATS} error={null} windowDays={30} />);

    expect(await screen.findByRole("link", { name: "Page one run" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));

    expect(await screen.findByRole("link", { name: "Page two run" })).toBeInTheDocument();
    expect(apiFetchPage).toHaveBeenNthCalledWith(
      1,
      "/admin/assist-runs?limit=30",
      expect.any(Object),
    );
    expect(apiFetchPage).toHaveBeenNthCalledWith(
      2,
      "/admin/assist-runs?limit=30&cursor=cur-2",
      expect.any(Object),
    );
  });
});
