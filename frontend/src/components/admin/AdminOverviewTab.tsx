"use client";

import { useState } from "react";

import { AdminAuditLogPanel } from "@/components/admin/AdminAuditLogPanel";
import {
  AdminKpiTile,
  BreakdownBar,
  StackedBarChart,
  percentDelta,
} from "@/components/admin/AdminCharts";
import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LABEL_TEXT, LIST_TILE } from "@/components/ui/form-styles";
import { ACCENT_RAMP, CHART_NEUTRAL } from "@/components/ui/styles";
import { adminWindowLabel, type AdminOverview, type AdminWindowDays, type AssistStats } from "@/lib/admin";
import type { ReadableError } from "@/lib/errors";
import { formatInstant, formatNumber, formatUsd, pluralNoun } from "@/lib/format";
import { CAPTURE_DEVICE_LABELS, type CaptureDevice } from "@/lib/sources";

const ORIGIN_LABELS: Record<string, string> = {
  manual: "Manual",
  assist: "Assist",
  x_bot: "X bot",
  bluesky_bot: "Bluesky bot",
  x_archive: "X archive",
  osa: "OSA import",
  azimut: "Azimut",
};

const BOT_OUTCOME_LABELS: Record<string, string> = {
  created: "Created",
  updated: "Updated",
  inherited: "Inherited",
  no_detection: "No detection",
  no_account: "Unlinked account",
  skipped: "Skipped",
  self: "Self mention",
  failed: "Failed",
  queued: "Queued",
  running: "Running",
};

type ActivityScope = "all" | "publishing" | "sources" | "assist";

const ACTIVITY_SERIES_BY_SCOPE: Record<
  ActivityScope,
  Array<{ key: string; label: string; paint: string }>
> = {
  all: [
    { key: "geolocated", label: "Geolocated", paint: ACCENT_RAMP[0] },
    { key: "sources", label: "Sources", paint: ACCENT_RAMP[2] },
    { key: "drafts", label: "Drafts", paint: "bg-neutral-500" },
    { key: "assist", label: "Assist runs", paint: "bg-neutral-700" },
  ],
  publishing: [
    { key: "geolocated", label: "Geolocated", paint: ACCENT_RAMP[0] },
    { key: "drafts", label: "Drafts", paint: "bg-neutral-500" },
  ],
  sources: [{ key: "sources", label: "Sources", paint: ACCENT_RAMP[0] }],
  assist: [{ key: "assist", label: "Assist runs", paint: ACCENT_RAMP[0] }],
};

const BOT_SERIES = [
  { key: "x", label: "X bot", paint: ACCENT_RAMP[0] },
  { key: "bluesky", label: "Bluesky bot", paint: "bg-neutral-500" },
];

export function AdminOverviewTab({
  overview,
  overviewError,
  assistStats,
  windowDays,
  onSelectTab,
}: {
  overview: AdminOverview | null;
  overviewError: ReadableError | null;
  assistStats: AssistStats | null;
  windowDays: AdminWindowDays;
  onSelectTab: (tab: "overview" | "assist" | "analysts" | "moderation") => void;
}) {
  const [activityScope, setActivityScope] = useState<ActivityScope>("all");

  if (overviewError && !overview) {
    return (
      <Card as="section">
        <ErrorNotice error={overviewError} />
      </Card>
    );
  }

  if (!overview) {
    return (
      <Card as="section">
        <PageLoading variant="compact" className="py-4" />
      </Card>
    );
  }

  const win = adminWindowLabel(windowDays);
  const isHourly = windowDays === 1;
  const det = overview.detection_stats;
  const rejectRate =
    det.machine_total > 0 ? `${(det.reject_rate * 100).toFixed(1)}%` : "N/A";

  const activityData = overview.daily_activity.map((b) => ({
    date: b.date,
    values: {
      geolocated: b.geolocated_events,
      sources: b.new_sources,
      drafts: b.draft_events,
      assist: b.assist_runs,
    },
  }));

  const botData = overview.daily_activity.map((b) => ({
    date: b.date,
    values: {
      x: b.x_bot_mentions,
      bluesky: b.bluesky_bot_mentions,
    },
  }));

  const originSegments = overview.events_by_origin.map((entry, idx) => ({
    key: entry.key,
    label: ORIGIN_LABELS[entry.key] ?? entry.key,
    count: entry.count,
    paint: idx < ACCENT_RAMP.length ? ACCENT_RAMP[idx] : CHART_NEUTRAL,
  }));

  const deviceSegments = overview.sources_by_capture_device.map((entry, idx) => ({
    key: entry.key,
    label:
      entry.key === "unspecified"
        ? "Unspecified"
        : (CAPTURE_DEVICE_LABELS[entry.key as CaptureDevice] ?? entry.key),
    count: entry.count,
    paint:
      entry.key === "unspecified"
        ? CHART_NEUTRAL
        : ACCENT_RAMP[Math.min(idx, ACCENT_RAMP.length - 1)],
  }));

  const botOutcomeSegments = overview.bot_outcomes.map((entry, idx) => ({
    key: entry.key,
    label: BOT_OUTCOME_LABELS[entry.key] ?? entry.key,
    count: entry.count,
    paint:
      entry.key === "failed"
        ? "bg-red-500/80"
        : entry.key === "no_account" || entry.key === "no_detection" || entry.key === "skipped"
          ? CHART_NEUTRAL
          : ACCENT_RAMP[Math.min(idx, ACCENT_RAMP.length - 1)],
  }));

  const budgetPct =
    assistStats && assistStats.monthly_budget_usd > 0
      ? Math.round((assistStats.month_spend_usd / assistStats.monthly_budget_usd) * 100)
      : null;

  const pipes = overview.pipelines;

  return (
    <div className="space-y-6">
      {overviewError && <ErrorNotice error={overviewError} />}

      {/* KPI Row 1: analysts, publishing, assist spend, moderation */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <AdminKpiTile
          value={formatNumber(overview.active_users)}
          label={`Active analysts (${win})`}
          hint={`${formatNumber(overview.total_users)} total · +${overview.new_users} new`}
          onClick={() => onSelectTab("analysts")}
        />
        <AdminKpiTile
          value={`+${formatNumber(overview.period_geolocated_events)}`}
          label={`Geolocated (${win})`}
          delta={percentDelta(
            overview.period_geolocated_events,
            overview.prev_period_geolocated_events,
          )}
          hint={`${formatNumber(overview.total_geolocated_events)} total live`}
        />
        <AdminKpiTile
          value={assistStats ? formatUsd(assistStats.month_spend_usd) : "..."}
          label="Assist spend (month)"
          hint={
            assistStats
              ? budgetPct !== null
                ? `${budgetPct}% of ${formatUsd(assistStats.monthly_budget_usd)} · ${assistStats.active_runs} active`
                : `${assistStats.month_total_runs} runs · ${assistStats.active_runs} active`
              : "Loading assist stats"
          }
          onClick={() => onSelectTab("assist")}
        />
        <AdminKpiTile
          value={formatNumber(overview.open_reports)}
          label="Open reports"
          hint={`${formatNumber(overview.total_reports)} total logged`}
          onClick={() => onSelectTab("moderation")}
        />
      </div>

      {/* KPI Row 2: sources, drafts, bot usage, peer approvals & records */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <AdminKpiTile
          value={`+${formatNumber(overview.period_sources)}`}
          label={`Sources (${win})`}
          delta={percentDelta(overview.period_sources, overview.prev_period_sources)}
          hint={`${formatNumber(overview.total_sources)} total · ${formatNumber(overview.draft_sources)} draft v0`}
        />
        <AdminKpiTile
          value={`+${formatNumber(overview.period_draft_events)}`}
          label={`New drafts (${win})`}
          delta={percentDelta(overview.period_draft_events, overview.prev_period_draft_events)}
          hint={`${formatNumber(overview.total_draft_events)} live · ${formatNumber(overview.period_closed_drafts)} dismissed`}
        />
        <AdminKpiTile
          value={formatNumber(overview.period_bot_mentions)}
          label={`Bot mentions (${win})`}
          delta={percentDelta(overview.period_bot_mentions, overview.prev_period_bot_mentions)}
          hint={`${formatNumber(overview.period_bot_events_created)} ${pluralNoun(overview.period_bot_events_created, "draft")} · ${overview.period_bot_unique_analysts} ${pluralNoun(overview.period_bot_unique_analysts, "handle")}`}
        />
        <AdminKpiTile
          value={`+${formatNumber(overview.period_approvals)}`}
          label={`Peer approvals (${win})`}
          delta={percentDelta(overview.period_approvals, overview.prev_period_approvals)}
          hint={`${formatNumber(overview.total_cases)} ${pluralNoun(overview.total_cases, "case")} (+${overview.period_cases}) · ${formatNumber(overview.total_sites)} ${pluralNoun(overview.total_sites, "site")} (+${overview.period_sites})`}
        />
      </div>

      {/* Activity charts: publishing/intake + bot usage */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <header className="flex flex-wrap items-center justify-between gap-2">
            <SectionEyebrow
              title={`${isHourly ? "Hourly" : "Daily"} publishing & intake (${win})`}
              margin="none"
            />
            <SegmentedControl<ActivityScope>
              aria-label="Activity series"
              value={activityScope}
              onChange={setActivityScope}
              options={[
                { value: "all", label: "All" },
                { value: "publishing", label: "Events" },
                { value: "sources", label: "Sources" },
                { value: "assist", label: "Assist" },
              ]}
            />
          </header>
          <StackedBarChart
            data={activityData}
            series={ACTIVITY_SERIES_BY_SCOPE[activityScope]}
            unitLabel="items"
            emptyText="No publishing, source, or assist activity in this window."
          />
        </Card>

        <Card as="section" className="min-w-0">
          <header className="flex flex-wrap items-center justify-between gap-2">
            <SectionEyebrow
              title={`${isHourly ? "Hourly" : "Daily"} bot mentions (${win})`}
              margin="none"
            />
            <span className="text-xs text-neutral-500 tabular-nums">
              {formatNumber(overview.period_bot_events_created)}{" "}
              {pluralNoun(overview.period_bot_events_created, "draft")} created
            </span>
          </header>
          <StackedBarChart
            data={botData}
            series={BOT_SERIES}
            unitLabel="mentions"
            emptyText="No X or Bluesky bot mentions in this window."
          />
        </Card>
      </div>

      {/* Breakdowns: event origins & capture devices + bot outcomes & top bot handles */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <div className="space-y-5">
            <div>
              <SectionEyebrow title={`Events by origin (${win})`} as="h3" margin="sm" />
              <BreakdownBar
                segments={originSegments}
                emptyText="No events created in this window."
              />
            </div>

            <div className="border-t border-neutral-800 pt-4">
              <SectionEyebrow
                title={`Sources by capture device (${win})`}
                as="h3"
                margin="sm"
              />
              <BreakdownBar
                segments={deviceSegments}
                emptyText="No sources created in this window."
              />
            </div>
          </div>
        </Card>

        <Card as="section" className="min-w-0">
          <div className="space-y-5">
            <div>
              <SectionEyebrow title={`Bot outcomes (${win})`} as="h3" margin="sm" />
              <BreakdownBar
                segments={botOutcomeSegments}
                emptyText="No bot mentions processed in this window."
              />
            </div>

            <div className="border-t border-neutral-800 pt-4">
              <SectionEyebrow title={`Top bot users (${win})`} as="h3" margin="sm" />
              {overview.top_bot_analysts.length === 0 ? (
                <p className="text-xs text-neutral-500">No bot activity in this window.</p>
              ) : (
                <div className="relative overflow-x-auto">
                  <table className="w-full text-left">
                    <thead>
                      <tr className={LABEL_TEXT}>
                        <th className="py-1.5 pr-3 font-medium">Handle</th>
                        <th className="py-1.5 pr-3 font-medium">Platform</th>
                        <th className="py-1.5 pr-3 font-medium text-right">Mentions</th>
                        <th className="py-1.5 font-medium text-right">Drafts</th>
                      </tr>
                    </thead>
                    <tbody>
                      {overview.top_bot_analysts.map((row) => (
                        <tr
                          key={`${row.platform}:${row.handle}`}
                          className="border-b border-neutral-800 last:border-0"
                        >
                          <td className="py-1.5 pr-3 text-xs text-neutral-200 whitespace-nowrap">
                            @{row.handle}
                          </td>
                          <td className="py-1.5 pr-3 whitespace-nowrap">
                            <Pill tone="neutral">
                              {row.platform === "x" ? "X" : "Bluesky"}
                            </Pill>
                          </td>
                          <td className="py-1.5 pr-3 text-xs text-neutral-300 text-right tabular-nums">
                            {row.mention_count}
                          </td>
                          <td className="py-1.5 text-xs text-neutral-400 text-right tabular-nums">
                            {row.events_created}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </Card>
      </div>

      {/* Draft quality + Ingestion pipeline health */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card as="section" className="min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <SectionEyebrow title="Draft quality" margin="none" />
            <span className="text-xs text-neutral-400 tabular-nums">
              {det.machine_rejected}/{det.machine_total} rejected ({rejectRate})
            </span>
          </div>
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            <div className={LIST_TILE}>
              <div className="text-base font-semibold text-neutral-100 tabular-nums">
                {det.pending}
              </div>
              <div className="text-[11px] text-neutral-400">Pending machine</div>
            </div>
            <div className={LIST_TILE}>
              <div className="text-base font-semibold text-neutral-100 tabular-nums">
                {det.pending_missing_source_media}
              </div>
              <div className="text-[11px] text-neutral-400">No source media</div>
            </div>
            <div className={LIST_TILE}>
              <div className="text-base font-semibold text-neutral-100 tabular-nums">
                {det.pending_missing_proof_image}
              </div>
              <div className="text-[11px] text-neutral-400">No proof image</div>
            </div>
            <div className={LIST_TILE}>
              <div className="text-base font-semibold text-neutral-100 tabular-nums">
                {det.pending_missing_source_url}
              </div>
              <div className="text-[11px] text-neutral-400">No source URL</div>
            </div>
          </div>
        </Card>

        <Card as="section" className="min-w-0">
          <SectionEyebrow title={`Ingestion pipelines (${win})`} margin="none" />
          <div className="space-y-2">
            <div className={`${LIST_TILE} flex flex-wrap items-center justify-between gap-2`}>
              <div className="flex items-center gap-2">
                <span className="text-xs font-medium text-neutral-200">X bot</span>
                <Pill tone={pipes.x_bot_failed_window > 0 ? "danger" : "neutral"}>
                  {pipes.x_bot_queued} queued
                </Pill>
              </div>
              <div className="text-xs text-neutral-400 tabular-nums">
                {pipes.x_bot_done_window} done · {pipes.x_bot_failed_window} failed
                <span className="text-neutral-500">
                  {" · "}
                  {pipes.x_bot_last_polled_at
                    ? formatInstant(pipes.x_bot_last_polled_at)
                    : "Never polled"}
                </span>
              </div>
            </div>

            <div className={`${LIST_TILE} flex flex-wrap items-center justify-between gap-2`}>
              <div className="flex items-center gap-2">
                <span className="text-xs font-medium text-neutral-200">Bluesky bot</span>
                <Pill tone={pipes.bluesky_bot_failed_window > 0 ? "danger" : "neutral"}>
                  {pipes.bluesky_bot_queued} queued
                </Pill>
              </div>
              <div className="text-xs text-neutral-400 tabular-nums">
                {pipes.bluesky_bot_done_window} done · {pipes.bluesky_bot_failed_window} failed
                <span className="text-neutral-500">
                  {" · "}
                  {pipes.bluesky_bot_last_polled_at
                    ? formatInstant(pipes.bluesky_bot_last_polled_at)
                    : "Never polled"}
                </span>
              </div>
            </div>

            <div className={`${LIST_TILE} flex flex-wrap items-center justify-between gap-2`}>
              <div className="flex items-center gap-2">
                <span className="text-xs font-medium text-neutral-200">Archive imports</span>
                <Pill tone={pipes.archive_imports_failed_window > 0 ? "danger" : "neutral"}>
                  {pipes.archive_imports_active} active
                </Pill>
              </div>
              <div className="text-xs text-neutral-400 tabular-nums">
                {pipes.archive_imports_done_window} done · {pipes.archive_imports_failed_window}{" "}
                failed
                <span className="text-neutral-500">
                  {" · "}
                  {overview.analysts_with_geolocations} publishing analysts
                </span>
              </div>
            </div>
          </div>
        </Card>
      </div>

      <AdminAuditLogPanel />
    </div>
  );
}
