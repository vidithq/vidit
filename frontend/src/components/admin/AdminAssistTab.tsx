"use client";

import Link from "next/link";

import { AdminAssistRunsTable } from "@/components/admin/AdminAssistRunsTable";
import {
  AdminKpiTile,
  BreakdownBar,
  BudgetProgressBar,
  StackedBarChart,
  TrendLineChart,
  percentDelta,
  ratePointDelta,
} from "@/components/admin/AdminCharts";
import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { LABEL_TEXT, LIST_TILE } from "@/components/ui/form-styles";
import { ACCENT_RAMP, CHART_NEUTRAL, TEXT_LINK } from "@/components/ui/styles";
import { adminWindowLabel, type AdminWindowDays, type AssistStats } from "@/lib/admin";
import { ASSIST_SOURCE_KIND_LABELS, formatAssistDuration, type AssistSourceKind } from "@/lib/assist";
import type { ReadableError } from "@/lib/errors";
import { formatInstant, formatUsd, pluralNoun } from "@/lib/format";
import { profileHref } from "@/lib/routes";

const OUTCOME_SERIES = [
  { key: "place", label: "Place found / Proof built", paint: ACCENT_RAMP[0] },
  { key: "area", label: "Search lead", paint: ACCENT_RAMP[2] },
  { key: "multiple_locations", label: "Multiple locations", paint: "bg-amber-500/80" },
  { key: "none", label: "Not found", paint: "bg-neutral-500" },
  { key: "failed", label: "Failed", paint: "bg-red-500/80" },
  { key: "cancelled", label: "Cancelled", paint: CHART_NEUTRAL },
];

const MIN_PREV_BASELINE_RUNS = 5;

function formatDurationTick(seconds: number): string {
  return formatAssistDuration(seconds) ?? `${Math.round(seconds)}s`;
}

export function AdminAssistTab({
  stats,
  error,
  windowDays,
}: {
  stats: AssistStats | null;
  error: ReadableError | null;
  windowDays: AdminWindowDays;
}) {
  if (error && !stats) {
    return (
      <Card as="section">
        <ErrorNotice error={error} />
      </Card>
    );
  }

  if (!stats) {
    return (
      <Card as="section">
        <PageLoading variant="compact" className="py-4" />
      </Card>
    );
  }

  const win = adminWindowLabel(windowDays);
  const isHourly = windowDays === 1;
  const hasPrevBaseline = stats.prev_period_total_runs >= MIN_PREV_BASELINE_RUNS;
  const todayTotal = stats.today_geolocate_runs + stats.today_prove_runs;
  const placeRatePct =
    stats.period_place_rate !== null && stats.period_place_rate !== undefined
      ? `${Math.round(stats.period_place_rate * 100)}%`
      : "N/A";
  const failRatePct =
    stats.period_failure_rate !== null && stats.period_failure_rate !== undefined
      ? `${Math.round(stats.period_failure_rate * 100)}%`
      : "N/A";
  const publishConversion =
    stats.period_place_runs > 0
      ? `${Math.round((stats.period_published_runs / stats.period_place_runs) * 100)}%`
      : "N/A";

  const runsByDay = stats.daily_series.map((d) => ({
    date: d.date,
    values: {
      place: d.place_runs,
      area: d.area_runs,
      multiple_locations: d.multiple_locations_runs ?? 0,
      none: d.none_runs,
      failed: d.failed_runs,
      cancelled: d.cancelled_runs,
    },
  }));

  const cumulativeSpendSeries = stats.daily_series.reduce<
    Array<{ date: string; value: number; barValue: number }>
  >((acc, d) => {
    const prev = acc.length > 0 ? acc[acc.length - 1].value : 0;
    acc.push({
      date: d.date,
      value: Number((prev + d.spend_usd).toFixed(4)),
      barValue: d.spend_usd,
    });
    return acc;
  }, []);

  const avgCostTrend = stats.daily_series.map((d) => ({
    date: d.date,
    value: d.avg_cost_usd ?? null,
  }));

  const avgDurationTrend = stats.daily_series.map((d) => ({
    date: d.date,
    value: d.avg_duration_s ?? null,
  }));

  const outcomeSegments = [
    { key: "place", label: "Place found / Proof built", count: stats.period_place_runs, paint: ACCENT_RAMP[0] },
    { key: "area", label: "Search lead", count: stats.period_area_runs, paint: ACCENT_RAMP[2] },
    {
      key: "multiple_locations",
      label: "Multiple locations",
      count: stats.period_multiple_locations_runs ?? 0,
      paint: "bg-amber-500/80",
    },
    { key: "none", label: "Not found", count: stats.period_none_runs, paint: "bg-neutral-500" },
    { key: "failed", label: "Failed", count: stats.period_failed_runs, paint: "bg-red-500/80" },
    { key: "cancelled", label: "Cancelled", count: stats.period_cancelled_runs, paint: CHART_NEUTRAL },
  ];

  const modeSegments = [
    { key: "geolocate", label: "Geolocate", count: stats.period_geolocate_runs, paint: ACCENT_RAMP[0] },
    { key: "prove", label: "Build proof", count: stats.period_prove_runs, paint: ACCENT_RAMP[3] },
  ];

  const sourceKindSegments = stats.by_source_kind.map((item, idx) => ({
    key: item.key,
    label: ASSIST_SOURCE_KIND_LABELS[item.key as AssistSourceKind] ?? item.key,
    count: item.count,
    paint: ACCENT_RAMP[Math.min(idx, ACCENT_RAMP.length - 1)],
  }));

  const medianDur = formatAssistDuration(stats.period_median_duration_s) ?? "N/A";
  const avgDur = formatAssistDuration(stats.period_avg_duration_s) ?? "N/A";
  const p90Dur = formatAssistDuration(stats.period_p90_duration_s) ?? "N/A";

  return (
    <div className="space-y-6">
      {error && <ErrorNotice error={error} />}

      {/* Status + Budget trajectory */}
      <Card as="section">
        <header className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <SectionEyebrow title="Geolocation assist" margin="none" />
            <p className="mt-0.5 text-xs text-neutral-500">
              {stats.enabled ? (
                <>
                  Limits: {stats.daily_geolocate_limit} geolocate / {stats.daily_prove_limit} prove
                  per user per day.{" "}
                  {stats.allowed_usernames.length > 0
                    ? `Allowlist: admins + ${stats.allowed_usernames.join(", ")}.`
                    : "Open to all signed-in accounts."}
                </>
              ) : (
                "Provider is not configured on this instance."
              )}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Pill tone={stats.enabled ? "accent" : "neutral"}>
              {stats.enabled ? "Enabled" : "Disabled"}
            </Pill>
            {stats.active_runs > 0 && <Pill tone="accent">{stats.active_runs} active</Pill>}
            {stats.allowed_usernames.length > 0 && (
              <Pill tone="secondary">Allowlist ({stats.allowed_usernames.length})</Pill>
            )}
            {stats.budget_exhausted && <Pill tone="danger">Budget reached</Pill>}
          </div>
        </header>

        <BudgetProgressBar
          spendUsd={stats.month_spend_usd}
          projectedUsd={stats.month_projected_spend_usd}
          budgetUsd={stats.monthly_budget_usd}
          formatMoney={formatUsd}
        />

        {/* Primary KPI strip: spend, unit economics, and place rate */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <AdminKpiTile
            value={formatUsd(stats.period_spend_usd)}
            label={`Spend (${win})`}
            delta={
              hasPrevBaseline
                ? percentDelta(stats.period_spend_usd, stats.prev_period_spend_usd, {
                    lowerIsBetter: true,
                  })
                : null
            }
            hint={`Today: ${formatUsd(stats.today_spend_usd)} (${todayTotal} ${pluralNoun(todayTotal, "run")})`}
          />
          <AdminKpiTile
            value={
              stats.period_avg_cost_usd !== null && stats.period_avg_cost_usd !== undefined
                ? formatUsd(stats.period_avg_cost_usd)
                : "N/A"
            }
            label={`Avg cost / run (${win})`}
            delta={
              hasPrevBaseline
                ? percentDelta(stats.period_avg_cost_usd, stats.prev_period_avg_cost_usd, {
                    lowerIsBetter: true,
                  })
                : null
            }
            hint={
              stats.month_avg_cost_usd !== null && stats.month_avg_cost_usd !== undefined
                ? `Month avg: ${formatUsd(stats.month_avg_cost_usd)}`
                : "No costed runs yet"
            }
          />
          <AdminKpiTile
            value={
              stats.period_cost_per_place_usd !== null &&
              stats.period_cost_per_place_usd !== undefined
                ? formatUsd(stats.period_cost_per_place_usd)
                : "N/A"
            }
            label={`Avg cost / located (${win})`}
            delta={
              hasPrevBaseline
                ? percentDelta(
                    stats.period_cost_per_place_usd,
                    stats.prev_period_cost_per_place_usd,
                    { lowerIsBetter: true },
                  )
                : null
            }
            hint={
              stats.period_place_avg_cost_usd !== null &&
              stats.period_place_avg_cost_usd !== undefined
                ? `Place run avg: ${formatUsd(stats.period_place_avg_cost_usd)}`
                : "No located runs yet"
            }
          />
          <AdminKpiTile
            value={placeRatePct}
            label={`Place rate (${win})`}
            delta={
              hasPrevBaseline
                ? ratePointDelta(stats.period_place_rate, stats.prev_period_place_rate)
                : null
            }
            hint={`${stats.period_place_runs} place · ${publishConversion} published`}
          />
        </div>

        {/* Secondary operational KPI strip */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <AdminKpiTile
            value={String(stats.period_total_runs)}
            label={`Runs (${win})`}
            delta={
              hasPrevBaseline
                ? percentDelta(stats.period_total_runs, stats.prev_period_total_runs)
                : null
            }
            hint={`${stats.period_geolocate_runs} geo · ${stats.period_prove_runs} prove${
              stats.active_runs > 0 ? ` · ${stats.active_runs} active` : ""
            }`}
          />
          <AdminKpiTile
            value={medianDur}
            label={`Median duration (${win})`}
            delta={
              hasPrevBaseline
                ? percentDelta(
                    stats.period_median_duration_s,
                    stats.prev_period_median_duration_s,
                    { lowerIsBetter: true },
                  )
                : null
            }
            hint={`Avg ${avgDur} · p90 ${p90Dur}`}
          />
          <AdminKpiTile
            value={failRatePct}
            label={`Failure rate (${win})`}
            delta={
              hasPrevBaseline
                ? ratePointDelta(stats.period_failure_rate, stats.prev_period_failure_rate, {
                    lowerIsBetter: true,
                  })
                : null
            }
            hint={`${stats.period_failed_runs} failed · ${stats.period_cancelled_runs} cancelled`}
          />
          <AdminKpiTile
            value={String(stats.period_published_runs)}
            label={`Published events (${win})`}
            hint={
              stats.period_place_runs > 0
                ? `${publishConversion} of place runs published`
                : "From assist drafts"
            }
          />
        </div>
      </Card>

      {/* Volume & cumulative spend */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Runs by outcome (${win})`} margin="none" />
          <StackedBarChart
            data={runsByDay}
            series={OUTCOME_SERIES}
            unitLabel="runs"
            emptyText="No assist runs in this window."
          />
        </Card>

        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Spend trajectory (${win})`} margin="none" />
          <TrendLineChart
            data={cumulativeSpendSeries}
            formatValue={formatUsd}
            formatBarValue={formatUsd}
            lineLabel="Cumulative"
            barLabel={isHourly ? "Hourly" : "Daily"}
            referenceLine={windowDays === 30 && stats.monthly_budget_usd > 0 ? stats.monthly_budget_usd : null}
            referenceLabel="Monthly cap"
            emptyText="No costed assist runs in this window."
          />
        </Card>
      </div>

      {/* Price & performance trends */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Avg cost per run trend (${win})`} margin="none" />
          <TrendLineChart
            data={avgCostTrend}
            formatValue={formatUsd}
            lineLabel={isHourly ? "Hourly avg cost" : "Daily avg cost"}
            referenceLine={stats.period_avg_cost_usd}
            referenceLabel="Window avg"
            tightDomain
            emptyText="No costed runs in this window."
          />
        </Card>

        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Avg duration trend (${win})`} margin="none" />
          <TrendLineChart
            data={avgDurationTrend}
            formatValue={formatDurationTick}
            lineLabel={isHourly ? "Hourly avg time" : "Daily avg time"}
            referenceLine={stats.period_avg_duration_s}
            referenceLabel="Window avg"
            tightDomain
            emptyText="No timed runs in this window."
          />
        </Card>
      </div>

      {/* Final outcomes & mode / input mix */}
      <Card as="section">
        <div className="grid gap-6 lg:grid-cols-2">
          <div>
            <SectionEyebrow title={`Final outcomes (${win})`} as="h3" margin="sm" />
            <BreakdownBar
              segments={outcomeSegments}
              emptyText="No completed runs in this window."
            />
          </div>
          <div className="space-y-4">
            <div>
              <SectionEyebrow title="Mode split" as="h3" margin="sm" />
              <BreakdownBar segments={modeSegments} emptyText="No runs in this window." />
            </div>
            <div>
              <SectionEyebrow title="Input source kind" as="h3" margin="sm" />
              <BreakdownBar segments={sourceKindSegments} emptyText="No runs in this window." />
            </div>
          </div>
        </div>
      </Card>

      {/* Top analysts & Error breakdown */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Top analysts (${win})`} margin="none" />
          {stats.top_analysts.length === 0 ? (
            <p className="text-xs text-neutral-500">No analyst activity in this window.</p>
          ) : (
            <div className="relative overflow-x-auto">
              <table className="w-full text-left">
                <thead>
                  <tr className={LABEL_TEXT}>
                    <th className="py-2 pr-3 font-medium">Analyst</th>
                    <th className="py-2 pr-3 font-medium text-right">Runs</th>
                    <th className="py-2 pr-3 font-medium text-right">Place</th>
                    <th className="py-2 pr-3 font-medium text-right">Pub</th>
                    <th className="py-2 pr-3 font-medium text-right">Avg time</th>
                    <th className="py-2 font-medium text-right">Spend</th>
                  </tr>
                </thead>
                <tbody>
                  {stats.top_analysts.map((row) => {
                    const placePct =
                      row.run_count > 0 ? Math.round((row.place_runs / row.run_count) * 100) : 0;
                    return (
                      <tr key={row.username} className="border-b border-neutral-800 last:border-0">
                        <td className="py-2 pr-3 text-xs whitespace-nowrap">
                          <Link href={profileHref(row.username)} className={TEXT_LINK}>
                            {row.username}
                          </Link>
                          <span className="ml-1.5 text-[11px] text-neutral-500 tabular-nums">
                            {row.geolocate_runs}g/{row.prove_runs}p
                          </span>
                        </td>
                        <td className="py-2 pr-3 text-xs text-neutral-200 text-right tabular-nums">
                          {row.run_count}
                        </td>
                        <td className="py-2 pr-3 text-xs text-neutral-300 text-right tabular-nums whitespace-nowrap">
                          {row.place_runs} ({placePct}%)
                        </td>
                        <td className="py-2 pr-3 text-xs text-neutral-400 text-right tabular-nums">
                          {row.published_runs}
                        </td>
                        <td className="py-2 pr-3 font-mono text-xs text-neutral-400 text-right tabular-nums whitespace-nowrap">
                          {formatAssistDuration(row.avg_duration_s) ?? "N/A"}
                        </td>
                        <td className="py-2 font-mono text-xs text-neutral-200 text-right tabular-nums whitespace-nowrap">
                          {formatUsd(row.spend_usd)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card as="section" className="min-w-0">
          <div className="flex items-center justify-between gap-2">
            <SectionEyebrow title={`Errors (${win})`} margin="none" />
            {stats.period_failed_runs > 0 && (
              <Pill tone="danger">
                {stats.period_failed_runs} {pluralNoun(stats.period_failed_runs, "failure")}
              </Pill>
            )}
          </div>
          {stats.top_errors.length === 0 ? (
            <p className="text-xs text-neutral-500">No failed runs in this window.</p>
          ) : (
            <ul className="space-y-2 list-none">
              {stats.top_errors.map((err) => (
                <li key={err.message} className={`${LIST_TILE} space-y-1`}>
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-xs text-neutral-200 break-words">{err.message}</p>
                    <Pill tone="danger">{err.count}</Pill>
                  </div>
                  <div className="text-[11px] text-neutral-500 tabular-nums">
                    Last seen {formatInstant(err.last_seen_at)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      {/* Filterable runs table */}
      <AdminAssistRunsTable />
    </div>
  );
}
