"use client";

import { Suspense, useState } from "react";
import { notFound, useRouter, useSearchParams } from "next/navigation";

import { AdminAssistTab } from "@/components/admin/AdminAssistTab";
import { AdminKpiTile } from "@/components/admin/AdminCharts";
import { AdminOverviewTab } from "@/components/admin/AdminOverviewTab";
import { EventActionsPanel } from "@/components/admin/EventActionsPanel";
import { MaintenancePanel } from "@/components/admin/MaintenancePanel";
import { ManageAnalystsPanel } from "@/components/admin/ManageAnalystsPanel";
import { OnboardingPanel } from "@/components/admin/OnboardingPanel";
import { RecordTakedownPanel } from "@/components/admin/RecordTakedownPanel";
import { ReportsPanel } from "@/components/admin/ReportsPanel";
import { Button } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { useAdmin } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import {
  adminAssistStatsPath,
  adminOverviewPath,
  adminWindowLabel,
  type AdminOverview,
  type AdminWindowDays,
  type AssistStats,
} from "@/lib/admin";
import { formatNumber, formatUsd, pluralNoun } from "@/lib/format";

type AdminTab = "overview" | "assist" | "analysts" | "moderation";

const VALID_TABS: readonly AdminTab[] = ["overview", "assist", "analysts", "moderation"];

function parseTab(raw: string | null): AdminTab {
  return raw && (VALID_TABS as readonly string[]).includes(raw) ? (raw as AdminTab) : "overview";
}

function AdminConsole() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, loading: authLoading } = useRequireAuth();
  const { isAdmin, loading: adminLoading } = useAdmin();

  const tab = parseTab(searchParams.get("tab"));
  const [windowDays, setWindowDays] = useState<AdminWindowDays>(30);

  const { data: overview, error: overviewError } = useApiResource<AdminOverview>(
    isAdmin ? adminOverviewPath(windowDays) : null,
  );
  const { data: assistStats, error: assistError } = useApiResource<AssistStats>(
    isAdmin ? adminAssistStatsPath(windowDays) : null,
  );

  // Decide nothing until both probes resolve, else the first paint flashes "Loading -> 404".
  if (authLoading || adminLoading || !user) {
    return <PageLoading />;
  }

  if (!isAdmin) {
    notFound();
  }

  const selectTab = (next: AdminTab) => {
    const params = new URLSearchParams(searchParams.toString());
    if (next === "overview") params.delete("tab");
    else params.set("tab", next);
    const query = params.toString();
    router.replace(query ? `/admin?${query}` : "/admin", { scroll: false });
  };

  const openReports = overview?.open_reports ?? 0;
  const budgetPct =
    assistStats && assistStats.monthly_budget_usd > 0
      ? Math.round((assistStats.month_spend_usd / assistStats.monthly_budget_usd) * 100)
      : 0;
  const budgetAlert =
    assistStats !== null &&
    (assistStats.budget_exhausted || (assistStats.monthly_budget_usd > 0 && budgetPct >= 80));
  const failedJobs =
    overview !== null
      ? overview.pipelines.x_bot_failed_window +
        overview.pipelines.bluesky_bot_failed_window +
        overview.pipelines.archive_imports_failed_window
      : 0;

  const alerts: Array<{ key: string; text: string; target?: AdminTab; cta?: string }> = [];
  if (openReports > 0) {
    alerts.push({
      key: "reports",
      text: `${openReports} open ${pluralNoun(openReports, "content report")} waiting for review`,
      target: "moderation",
      cta: "Open moderation",
    });
  }
  if (budgetAlert && assistStats) {
    alerts.push({
      key: "budget",
      text: assistStats.budget_exhausted
        ? `Assist monthly budget reached (${formatUsd(assistStats.month_spend_usd)} / ${formatUsd(assistStats.monthly_budget_usd)})`
        : `Assist spend at ${budgetPct}% of monthly cap (${formatUsd(assistStats.month_spend_usd)} / ${formatUsd(assistStats.monthly_budget_usd)})`,
      target: "assist",
      cta: "Inspect Assist",
    });
  }
  if (failedJobs > 0) {
    alerts.push({
      key: "pipelines",
      text: `${failedJobs} failed ingestion ${pluralNoun(failedJobs, "job")} in the last ${adminWindowLabel(windowDays)}`,
      target: "overview",
    });
  }

  const showWindowControl = tab === "overview" || tab === "assist";

  return (
    <PageShell
      title="Admin"
      column="wide"
      actions={
        showWindowControl ? (
          <SegmentedControl<`${AdminWindowDays}`>
            aria-label="Time window"
            value={`${windowDays}`}
            onChange={(v) => setWindowDays(Number(v) as AdminWindowDays)}
            options={[
              { value: "1", label: "24h" },
              { value: "7", label: "7d" },
              { value: "30", label: "30d" },
              { value: "90", label: "90d" },
            ]}
          />
        ) : undefined
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SegmentedControl<AdminTab>
          aria-label="Admin sections"
          value={tab}
          onChange={selectTab}
          options={[
            { value: "overview", label: "Overview" },
            {
              value: "assist",
              label:
                assistStats && assistStats.active_runs > 0
                  ? `Assist (${assistStats.active_runs})`
                  : "Assist",
            },
            { value: "analysts", label: "Analysts" },
            {
              value: "moderation",
              label: openReports > 0 ? `Moderation (${openReports})` : "Moderation",
              tone: openReports > 0 ? "danger" : "accent",
            },
          ]}
        />
      </div>

      {alerts.length > 0 && (
        <Callout role="status" className="space-y-1.5">
          {alerts.map((alert) => (
            <div
              key={alert.key}
              className="flex flex-wrap items-center justify-between gap-2 text-xs"
            >
              <span>{alert.text}</span>
              {alert.target && alert.cta && alert.target !== tab && (
                <Button
                  action="show"
                  variant="ghost"
                  onClick={() => selectTab(alert.target!)}
                >
                  {alert.cta}
                </Button>
              )}
            </div>
          ))}
        </Callout>
      )}

      {tab === "overview" && (
        <AdminOverviewTab
          overview={overview}
          overviewError={overviewError}
          assistStats={assistStats}
          windowDays={windowDays}
          onSelectTab={selectTab}
        />
      )}

      {tab === "assist" && (
        <AdminAssistTab
          stats={assistStats}
          error={assistError}
          windowDays={windowDays}
        />
      )}

      {tab === "analysts" && (
        <div className="space-y-6">
          {overview && (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <AdminKpiTile
                value={formatNumber(overview.active_invite_codes)}
                label="Active invite codes"
              />
              <AdminKpiTile
                value={formatNumber(overview.redeemed_invite_codes)}
                label="Redeemed codes"
              />
              <AdminKpiTile
                value={formatNumber(overview.analysts_with_geolocations)}
                label="Publishing analysts"
                hint={`of ${formatNumber(overview.total_users)} live accounts`}
              />
            </div>
          )}
          <ManageAnalystsPanel />
          <OnboardingPanel />
        </div>
      )}

      {tab === "moderation" && (
        <div className="space-y-6">
          <ReportsPanel />
          <EventActionsPanel />
          <RecordTakedownPanel />
          <MaintenancePanel />
        </div>
      )}
    </PageShell>
  );
}

export default function AdminPage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <AdminConsole />
    </Suspense>
  );
}
