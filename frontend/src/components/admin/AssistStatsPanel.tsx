"use client";

import Link from "next/link";

import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { LIST_TILE } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import type { AssistStats } from "@/lib/admin";
import {
  ASSIST_MODE_LABELS,
  assistStatusBadge,
  formatAssistDuration,
} from "@/lib/assist";
import { formatDate, pluralNoun } from "@/lib/format";
import { assistRunHref, profileHref } from "@/lib/routes";

function formatUsd(amount: number): string {
  return `$${amount.toFixed(2)}`;
}

// Local to this panel: admin surfaces inline their markup rather than mint primitives.
function Stat({
  value,
  label,
  hint,
}: {
  value: string;
  label: string;
  hint?: string;
}) {
  return (
    <div className={LIST_TILE}>
      <div className="text-lg font-semibold text-neutral-100 tabular-nums">{value}</div>
      <div className="mt-0.5 text-xs text-neutral-400">{label}</div>
      {hint && <div className="mt-1 text-[11px] text-neutral-500">{hint}</div>}
    </div>
  );
}

export function AssistStatsPanel() {
  const { data: stats, error } = useApiResource<AssistStats>("/admin/assist-stats");

  const finishedMonth = stats
    ? stats.month_place_runs +
      stats.month_area_runs +
      stats.month_none_runs +
      stats.month_failed_runs
    : 0;
  const placeRate =
    stats && finishedMonth > 0
      ? `${Math.round((stats.month_place_runs / finishedMonth) * 100)}%`
      : "N/A";

  const budgetPct =
    stats && stats.monthly_budget_usd > 0
      ? Math.round((stats.month_spend_usd / stats.monthly_budget_usd) * 100)
      : null;

  const todayTotal = stats ? stats.today_geolocate_runs + stats.today_prove_runs : 0;

  return (
    <Card as="section">
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <SectionEyebrow title="Geolocation assist" margin="none" />
          {stats && (
            <p className="mt-0.5 text-xs text-neutral-500">
              {stats.enabled ? (
                <>
                  Limits: {stats.daily_geolocate_limit} geolocate / {stats.daily_prove_limit} prove
                  per user per day.{" "}
                  {stats.allowed_usernames.length > 0
                    ? `Restricted to admins + ${stats.allowed_usernames.join(", ")}.`
                    : "Open to all signed-in accounts."}
                </>
              ) : (
                "Provider is not configured on this instance."
              )}
            </p>
          )}
        </div>
        {stats && (
          <div className="flex flex-wrap items-center gap-1.5">
            <Pill tone={stats.enabled ? "accent" : "neutral"}>
              {stats.enabled ? "Enabled" : "Disabled"}
            </Pill>
            {stats.allowed_usernames.length > 0 && (
              <Pill tone="secondary">
                Allowlist ({stats.allowed_usernames.length})
              </Pill>
            )}
            {stats.budget_exhausted && <Pill tone="danger">Budget reached</Pill>}
          </div>
        )}
      </header>

      {error && <ErrorNotice error={error} />}

      {stats === null && !error && <PageLoading variant="compact" className="py-2" />}

      {stats !== null && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat
              value={formatUsd(stats.month_spend_usd)}
              label="Month spend (UTC)"
              hint={
                stats.monthly_budget_usd > 0
                  ? `of ${formatUsd(stats.monthly_budget_usd)} (${budgetPct}%)`
                  : "No monthly cap"
              }
            />
            <Stat
              value={`${todayTotal} ${pluralNoun(todayTotal, "run")}`}
              label="Today (UTC)"
              hint={`${formatUsd(stats.today_spend_usd)} · ${stats.today_geolocate_runs} geo, ${stats.today_prove_runs} prove`}
            />
            <Stat
              value={String(stats.active_runs)}
              label="Active now"
              hint="Queued or running"
            />
            <Stat
              value={placeRate}
              label="Place rate (month)"
              hint={
                stats.month_avg_cost_usd !== null && stats.month_avg_cost_usd !== undefined
                  ? `${stats.month_place_runs}/${finishedMonth} · avg ${formatUsd(stats.month_avg_cost_usd)}`
                  : `${stats.month_place_runs} place, ${stats.month_area_runs} area, ${stats.month_failed_runs} failed`
              }
            />
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat
              value={String(stats.month_total_runs)}
              label="Runs this month"
              hint={`${stats.month_geolocate_runs} geo, ${stats.month_prove_runs} prove`}
            />
            <Stat value={String(stats.month_place_runs)} label="Place found" />
            <Stat
              value={String(stats.month_area_runs + stats.month_none_runs)}
              label="Area / not found"
              hint={`${stats.month_area_runs} area, ${stats.month_none_runs} none`}
            />
            <Stat
              value={String(stats.month_failed_runs)}
              label="Failed"
              hint={
                stats.month_cancelled_runs > 0
                  ? `${stats.month_cancelled_runs} cancelled`
                  : undefined
              }
            />
          </div>

          {stats.recent_runs.length > 0 && (
            <div>
              <p className="mb-2 text-xs text-neutral-500">Recent runs (all users)</p>
              <div className="space-y-1.5">
                {stats.recent_runs.map((run) => {
                  const badge = assistStatusBadge(run.status, run.outcome, run.mode);
                  const dur = formatAssistDuration(run.duration_s);
                  return (
                    <div
                      key={run.id}
                      className={`${LIST_TILE} flex flex-wrap items-center justify-between gap-2`}
                    >
                      <div className="min-w-0 flex-1">
                        <Link
                          href={assistRunHref(run.id)}
                          className={`block truncate text-sm font-medium ${TEXT_LINK}`}
                        >
                          {run.title?.trim() || `${ASSIST_MODE_LABELS[run.mode]} run`}
                        </Link>
                        <p className="text-xs text-neutral-500">
                          <Link
                            href={profileHref(run.author_username)}
                            className="hover:text-neutral-300 hover:underline"
                          >
                            {run.author_username}
                          </Link>
                          {" · "}
                          {ASSIST_MODE_LABELS[run.mode]}
                          {" · "}
                          {formatDate(run.created_at)}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {dur && (
                          <span className="font-mono text-xs text-neutral-500 tabular-nums">
                            {dur}
                          </span>
                        )}
                        {run.cost_usd !== null && run.cost_usd !== undefined && (
                          <span className="font-mono text-xs text-neutral-300 tabular-nums">
                            {formatUsd(run.cost_usd)}
                          </span>
                        )}
                        <Pill tone={badge.tone}>{badge.label}</Pill>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
