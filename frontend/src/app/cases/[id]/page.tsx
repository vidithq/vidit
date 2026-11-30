"use client";

import { useCallback, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { SquarePen } from "lucide-react";

import { CaseCoverage } from "@/components/cases/CaseCoverage";
import { CaseItems } from "@/components/cases/CaseItems";
import { CaseDetails, CaseShell } from "@/components/cases/CaseShell";
import { CaseSources } from "@/components/cases/CaseSources";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { WithheldBanner } from "@/components/WithheldBanner";
import { IconLink } from "@/components/ui/IconLink";
import { Card } from "@/components/ui/Card";
import { PageError, PageLoading } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useCaseSequence } from "@/hooks/useCaseSequence";
import {
  caseEditHref,
  caseHref,
  type CaseDetail,
} from "@/lib/cases";
import { downloadCaseOsa } from "@/lib/osa";
import { renderProof } from "@/components/records/ProofBody";
import { eventHref } from "@/lib/routes";

/**
 * One case page, on `CaseShell`: the title, the owner byline with a `Case` pill,
 * and the actions pinned top right. The main column holds **Description**, the owner's text at
 * reading size through `renderProof` (the card clamps its plain-text projection instead), then
 * **Events**, the chronological list of clickable event links, and **Sources**. The side column,
 * pinned while the list scrolls, holds **Coverage**, framing all case events on the map with the
 * hovered or focused event lit, then **Details**.
 *
 * Both sections read one sequence, walked once, so pins and rows describe the same caseRecord.
 *
 * Actions follow the unified record order: **Edit** for the owner, **Share** (`<ShareControl>`
 * with OSA export), and **Report** for every reader except the owner (signed out included, via
 * `useReportContent`). Deleting a case lives on `/cases/{id}/edit`. A withheld case, which
 * only an admin reads, says so under the header.
 */
export default function CasePage() {
  const params = useParams();
  const router = useRouter();
  const { user } = useAuth();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: caseRecord, error, refetch } = useApiResource<CaseDetail>(
    id ? `/cases/${id}` : null,
  );

  // The whole sequence, read once for both sections so pins and rows describe the same set.
  const {
    items: sequence,
    error: sequenceError,
    loading: sequenceLoading,
  } = useCaseSequence(id);

  const items = sequence ?? [];
  const [hoveredEventId, setHoveredEventId] = useState<string | null>(null);
  const openEvent = useCallback(
    (eventId: string) => {
      router.push(eventHref(eventId));
    },
    [router],
  );

  const isOwner = !!user && !!caseRecord && user.id === caseRecord.owner.id;

  // Called before the early returns like every hook here; works signed out, and the panel
  // renders under the header trigger.
  const report = useReportContent("case", id);

  if (error) return <PageError error={error} onRetry={refetch} backHref="/map" />;
  if (!caseRecord) return <PageLoading />;

  return (
    <CaseShell
      title={caseRecord.title}
      owner={caseRecord.owner}
      actions={
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          {isOwner && (
            <IconLink
              href={caseEditHref(caseRecord.id)}
              label="Edit this case"
              icon={<SquarePen size={14} />}
            />
          )}
          <ShareControl
            path={caseHref(caseRecord.id)}
            title={caseRecord.title}
            onExport={(format) => downloadCaseOsa(caseRecord.id, format)}
          />
          {!isOwner && report.trigger}
        </div>
      }
      panels={
        <>
          {caseRecord.hidden_at && <WithheldBanner since={caseRecord.hidden_at} noun="case" />}
          {/* Under the header, where the trigger is. */}
          {!isOwner && report.panel}
        </>
      }
      main={
        <>
          <section>
            <SectionEyebrow title="Description" />
            <Card dense>
              {/* Read back through the proof renderer; a description carries no images, so no graphic gate. */}
              <div className="text-sm text-neutral-300">{renderProof(caseRecord.description)}</div>
            </Card>
          </section>
          <CaseItems
            items={items}
            loading={sequenceLoading}
            error={sequenceError}
            onHover={setHoveredEventId}
          />
          <CaseSources sources={caseRecord.sources ?? []} />
        </>
      }
      side={
        <>
          <CaseCoverage
            events={items}
            activeId={hoveredEventId}
            onPointClick={openEvent}
          />
          <CaseDetails
            count={caseRecord.event_count}
            first={caseRecord.first_date}
            last={caseRecord.last_date}
            tags={caseRecord.tags}
            created={caseRecord.created_at}
          />
        </>
      }
    />
  );
}
