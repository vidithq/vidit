"use client";

import Link from "next/link";
import { assistRunItem } from "@/components/items";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { Item } from "@/components/ui/Item";
import { PageLoading } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import {
  formatQuotaResetUtc,
  type AssistQuotaRead,
  type AssistRunListItem,
} from "@/lib/assist";

/**
 * Sticky 280px right rail for `/assist`: daily quota summary and the signed-in analyst's five most
 * recent public runs.
 */
export function AssistRail({
  quota,
  runs,
  runsLoading,
  onStartTour,
}: {
  quota: AssistQuotaRead | null;
  runs: AssistRunListItem[] | null;
  runsLoading: boolean;
  onStartTour?: () => void;
}) {
  return (
    <div className="space-y-6">
      <section>
        <SectionEyebrow title="Quota" />
        <DetailCard label="Quota">
          <DetailRow
            label="Geolocate"
            value={quota ? `${quota.geolocate_used}/${quota.geolocate_limit}` : "0/0"}
          />
          <DetailRow
            label="Build proof"
            value={quota ? `${quota.prove_used}/${quota.prove_limit}` : "0/0"}
          />
          <DetailRow label="Resets" value={formatQuotaResetUtc(quota?.resets_at)} />
          {quota?.budget_exhausted && (
            <DetailRow label="Capacity" value="Monthly limit reached" />
          )}
        </DetailCard>
      </section>

      <section>
        <SectionEyebrow title="Recent runs" />
        <Card dense className="space-y-2 overflow-hidden">
          {runsLoading ? (
            <PageLoading variant="compact" />
          ) : !runs || runs.length === 0 ? (
            <p className="text-sm text-neutral-500">No runs yet.</p>
          ) : (
            runs.map((run) => (
              <Item key={run.id} variant="compact" {...assistRunItem(run)} />
            ))
          )}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-800 pt-2">
            {onStartTour && (
              <Button variant="ghost" action="guide" onClick={onStartTour}>
                Assist tutorial
              </Button>
            )}
            <Link href="/guide/assist" className={`text-xs ${TEXT_LINK}`}>
              Assist guide
            </Link>
          </div>
        </Card>
      </section>
    </div>
  );
}
