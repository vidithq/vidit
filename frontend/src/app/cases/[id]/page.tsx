"use client";

import { Suspense, useCallback } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { SquarePen } from "lucide-react";

import { CaseCoverage } from "@/components/cases/CaseCoverage";
import { CaseItems } from "@/components/cases/CaseItems";
import { CaseDetails, CaseShell } from "@/components/cases/CaseShell";
import { CaseSources } from "@/components/cases/CaseSources";
import { OsaExportMenu } from "@/components/osa/OsaExportMenu";
import { OsaWithdrawnBanner } from "@/components/osa/OsaMetadata";
import { useReportContent } from "@/components/report/useReportContent";
import ShareOnX from "@/components/share/ShareOnX";
import { WithheldBanner } from "@/components/ui/WithheldBanner";
import { IconLink } from "@/components/ui/IconLink";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { Card } from "@/components/ui/Card";
import { PageError, PageLoading } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useCaseSequence } from "@/hooks/useCaseSequence";
import { useMutation } from "@/hooks/useMutation";
import {
  caseEditHref,
  caseHref,
  caseMetaSegments,
  caseStepHref,
  deleteCase,
  readerStep,
  type CaseDetail,
} from "@/lib/cases";
import { downloadCaseOsa } from "@/lib/osa";
import { renderProof } from "@/lib/proof";
import { profileHref } from "@/lib/routes";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/**
 * One case page, on `CaseShell`: the title, the owner byline with a `Case` pill,
 * and the actions pinned top right. The main column holds **Description**, the owner's text at
 * reading size through `renderProof` (the card clamps its plain-text projection instead), then
 * **Events**, the chronological list with the current row lit; a click moves the step. The side
 * column, pinned while the list scrolls, holds **Coverage**, the items on the map with the
 * current one lit and its row of moves, then **Details**.
 *
 * Both sections read one sequence, walked once, so pins and rows describe the same caseRecord.
 *
 * Actions: **Share on X** (`<ShareOnX>`, a plain click since a case has no `detected`
 * state), **Report** for every reader but the owner (signed out included, via
 * `useReportContent`), then the owner's **Edit** and **Drop** (red trash under the two-click
 * confirm, landing on the owner's profile). Drop lives only here. A withheld case, which
 * only an admin reads, says so under the header.
 */
export default function CasePage() {
  // `useSearchParams` opts out of static prerender, so the body sits under Suspense.
  return (
    <Suspense fallback={<PageLoading />}>
      <CasePageBody />
    </Suspense>
  );
}

function CasePageBody() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: caseRecord, error, refetch } = useApiResource<CaseDetail>(
    id ? `/cases/${id}` : null,
  );

  // The whole sequence, read once for both sections: Coverage says `N of M` and the list picks a
  // step from the same set.
  const {
    items: sequence,
    error: sequenceError,
    loading: sequenceLoading,
  } = useCaseSequence(id);

  const items = sequence ?? [];
  // Clamped at read time, so a link to a step the case no longer holds opens on the
  // nearest real one, with no URL write.
  const step = readerStep(searchParams.get("step"), items.length);

  const goToStep = useCallback(
    (next: number) => {
      // `replace`, not `push`: stepping is reading one page, so Back leaves it. `scroll: false`
      // keeps the reader where they picked the step.
      router.replace(caseStepHref(id, next), { scroll: false });
    },
    [id, router],
  );

  const isOwner = !!user && !!caseRecord && user.id === caseRecord.owner.id;

  // Called before the early returns like every hook here; works signed out, and the panel
  // renders under the header trigger.
  const report = useReportContent("case", id);

  const drop = useMutation(() => deleteCase(id), {
    fallback: "Failed to drop the case",
    // Back to the owner's profile: this page no longer exists.
    onSuccess: () => router.push(profileHref(caseRecord?.owner.username ?? "")),
  });

  if (error) return <PageError error={error} onRetry={refetch} backHref="/map" />;
  if (!caseRecord) return <PageLoading />;

  return (
    <CaseShell
      title={caseRecord.title}
      owner={caseRecord.owner}
      actions={
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          <ShareOnX
            path={caseHref(caseRecord.id)}
            lines={[
              caseRecord.title,
              `by ${caseRecord.owner.username} · ${caseMetaSegments(caseRecord).join(" · ")}`,
            ]}
          />
          <OsaExportMenu
            iconOnly
            onExport={(format) => downloadCaseOsa(caseRecord.id, format)}
          />
          {!isOwner && report.trigger}
          {isOwner && (
            <>
              <IconLink
                href={caseEditHref(caseRecord.id)}
                label="Edit this case"
                icon={<SquarePen size={14} />}
              />
              <ConfirmButton
                icon
                label="Drop this case"
                disabled={drop.loading}
                onConfirm={drop.run}
              />
            </>
          )}
        </div>
      }
      panels={
        <>
          {caseRecord.hidden_at && <WithheldBanner since={caseRecord.hidden_at} noun="case" />}
          {caseRecord.withdrawn && <OsaWithdrawnBanner withdrawn={caseRecord.withdrawn} />}
          {/* Under the header, where the trigger is. */}
          {!isOwner && report.panel}
          {drop.error && (
            <ErrorNotice error={drop.error} />
          )}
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
            ownerUsername={caseRecord.owner.username}
            items={items}
            isOwner={isOwner}
            loading={sequenceLoading}
            error={sequenceError}
            step={step}
            onStep={goToStep}
          />
          <CaseSources
            caseId={caseRecord.id}
            caseTitle={caseRecord.title}
            sources={caseRecord.sources ?? []}
            isOwner={isOwner}
            onChanged={refetch}
          />
        </>
      }
      side={
        <>
          <CaseCoverage items={items} step={step} onStep={goToStep} />
          <CaseDetails
            count={caseRecord.event_count}
            first={caseRecord.first_date}
            last={caseRecord.last_date}
            conflicts={caseRecord.conflicts}
            tags={caseRecord.tags}
            topics={caseRecord.topics}
            license={caseRecord.license}
            origin={caseRecord.origin}
            created={caseRecord.created_at}
          />
        </>
      }
    />
  );
}
