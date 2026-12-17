import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { AssistStats } from "@/lib/admin";

const mockUseApiResource = vi.fn();
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (...args: unknown[]) => mockUseApiResource(...args),
}));

import { AssistStatsPanel } from "./AssistStatsPanel";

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
  month_none_runs: 1,
  month_failed_runs: 2,
  month_cancelled_runs: 0,
  month_spend_usd: 11.4,
  month_avg_cost_usd: 0.95,
  recent_runs: [
    {
      id: "run-1",
      mode: "geolocate",
      status: "succeeded",
      outcome: "place",
      title: "Pokrovsk rail siding",
      author_username: "analyst",
      cost_usd: 1.14,
      duration_s: 59,
      published_event_id: null,
      created_at: "2026-12-17T09:00:00Z",
    },
  ],
};

describe("AssistStatsPanel", () => {
  it("renders spend, quota summary, allowlist badge, and recent runs", () => {
    mockUseApiResource.mockReturnValue({ data: SAMPLE_STATS, error: null });
    render(<AssistStatsPanel />);

    expect(screen.getByText("Geolocation assist")).toBeInTheDocument();
    expect(screen.getByText("$11.40")).toBeInTheDocument();
    expect(screen.getByText("of $300.00 (4%)")).toBeInTheDocument();
    expect(screen.getByText("5 runs")).toBeInTheDocument();
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("Allowlist (1)")).toBeInTheDocument();
    expect(screen.getByText("Pokrovsk rail siding")).toBeInTheDocument();
    expect(screen.getByText("$1.14")).toBeInTheDocument();
    expect(screen.getAllByText("Place found")).toHaveLength(2);
  });
});
