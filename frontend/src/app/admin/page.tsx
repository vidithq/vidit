"use client";

import { notFound } from "next/navigation";

import { useRequireAuth } from "@/hooks/useRequireAuth";
import { useAdmin } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import type { AssistStats } from "@/lib/admin";
import { AssistRecentRuns } from "@/components/admin/AssistRecentRuns";
import { AssistStatsPanel } from "@/components/admin/AssistStatsPanel";
import { DetectionStatsPanel } from "@/components/admin/DetectionStatsPanel";
import { ReportsPanel } from "@/components/admin/ReportsPanel";
import { EventActionsPanel } from "@/components/admin/EventActionsPanel";
import { CaseModerationPanel } from "@/components/admin/CaseModerationPanel";
import { MaintenancePanel } from "@/components/admin/MaintenancePanel";
import { OnboardingPanel } from "@/components/admin/OnboardingPanel";
import { ManageAnalystsPanel } from "@/components/admin/ManageAnalystsPanel";
import { PageLoading, PageShell } from "@/components/ui/PageShell";

export default function AdminPage() {
  const { user, loading: authLoading } = useRequireAuth();
  const { isAdmin, loading: adminLoading } = useAdmin();
  const { data: assistStats, error: assistError } = useApiResource<AssistStats>(
    isAdmin ? "/admin/assist-stats" : null,
  );

  // Decide nothing until both probes resolve, else the first paint flashes "Loading… → 404".
  if (authLoading || adminLoading || !user) {
    return <PageLoading />;
  }

  if (!isAdmin) {
    notFound();
  }

  return (
    <PageShell
      title="Admin"
      rail={assistError ? null : <AssistRecentRuns runs={assistStats?.recent_runs ?? null} />}
      railLabel="Recent assist runs"
      narrowRail="below"
    >
      <OnboardingPanel />
      <AssistStatsPanel stats={assistStats} error={assistError} />
      <DetectionStatsPanel />
      <ManageAnalystsPanel />
      <ReportsPanel />
      <EventActionsPanel />
      <CaseModerationPanel />
      <MaintenancePanel />
    </PageShell>
  );
}
