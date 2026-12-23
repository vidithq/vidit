"use client";

import Link from "next/link";
import { assistRunItem } from "@/components/items";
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
}: {
  quota: AssistQuotaRead | null;
  runs: AssistRunListItem[] | null;
  runsLoading: boolean;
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
            <div className="space-y-1.5 text-sm text-neutral-500">
              <p>No runs yet.</p>
              <p className="text-xs">
                <Link href="/guide/assist" className={TEXT_LINK}>
                  Read the Assist guide
                </Link>
              </p>
            </div>
          ) : (
            runs.map((run) => (
              <Item key={run.id} variant="compact" {...assistRunItem(run)} />
            ))
          )}
        </Card>
      </section>
    </div>
  );
}
