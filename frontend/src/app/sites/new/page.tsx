"use client";

import { useId, useState } from "react";
import { useRouter } from "next/navigation";

import { siteItem } from "@/components/items";
import { PUBLISHING_LABEL, usePublishAction } from "@/components/records/PublishActions";
import { RecordShell } from "@/components/records/RecordShell";
import { SectionHeader } from "@/components/records/SectionHeader";
import {
  snapshotMismatchHeading,
  SnapshotMismatchList,
} from "@/components/sources/ArchivedCopies";
import { SourcesRow } from "@/components/sources/SourcesRow";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { Item } from "@/components/ui/Item";
import { PageColumns, PageLoading } from "@/components/ui/PageShell";
import { SiteKindCard, SiteNameField } from "@/components/sites/SiteFormFields";
import {
  SiteSourceEditor,
  SiteWriteActions,
  useSiteSourceDraft,
} from "@/components/sites/SiteSourceEditor";
import { ZoneEditor, useDrawHistory } from "@/components/sites/ZoneEditor";
import { useMapState } from "@/contexts/MapStateContext";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { GUIDE_ROUTES } from "@/lib/routes";
import { CONTOUR_REQUIREMENT, EMPTY_DRAW, drawReady, zoneFromVertices } from "@/lib/siteZone";
import {
  checkOverlaps,
  createSite,
  siteHref,
  type SiteKind,
  type SiteOverlap,
} from "@/lib/sites";
import { sourceName, sourceWriteError } from "@/lib/sources";

/** Probe for duplicates once the drawing rests. */
const OVERLAP_DEBOUNCE_MS = 500;

function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}

/**
 * Creates a site, on the site page's frame: the name typed in the page title like an event form's
 * Title, the write pinned top right, the Sources section with the first source in the main
 * column, then the side column's Location section, the contour drawn on the map, and its Details
 * section, the kind. Below `lg` the side column follows the main column, the site page's order.
 * A contour that shares area with an existing site confirms in a click-time dialog naming both
 * shares. One `POST /sites` writes it all.
 */
export default function NewSitePage() {
  const formId = useId();
  const router = useRouter();
  const { user, loading } = useRequireAuth();
  const { viewState } = useMapState();
  const history = useDrawHistory(EMPTY_DRAW);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<SiteKind | "">("");
  const source = useSiteSourceDraft();
  const [overlapResult, setOverlapResult] = useState<{ key: string; items: SiteOverlap[] }>({
    key: "",
    items: [],
  });
  const [confirmingPublish, setConfirmingPublish] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const zone = drawReady(history.state) ? zoneFromVertices(history.state.vertices) : null;
  const zoneKey = zone ? JSON.stringify(zone.coordinates) : "";

  useDebouncedEffect(
    () => {
      if (!zone) return;
      const controller = new AbortController();
      checkOverlaps(zone, controller.signal)
        .then((items) => {
          if (controller.signal.aborted) return;
          setOverlapResult({ key: zoneKey, items });
        })
        .catch(() => {});
      return () => controller.abort();
    },
    [zoneKey],
    OVERLAP_DEBOUNCE_MS,
  );

  const overlaps = zoneKey !== "" && overlapResult.key === zoneKey ? overlapResult.items : [];
  const hasOverlaps = overlaps.length > 0;
  const hasSnapshotMismatches = source.mismatchedSnapshots.length > 0;
  const hasWarnings = hasOverlaps || hasSnapshotMismatches;

  if (confirmingPublish && !hasWarnings) {
    setConfirmingPublish(false);
  }

  const missing = [
    ...source.missing,
    ...(zone ? [] : [CONTOUR_REQUIREMENT]),
    ...(name.trim() ? [] : ["Name"]),
    ...(kind ? [] : ["Kind"]),
  ];
  const flagged = attempt > 0;

  const create = useMutation(
    () =>
      createSite({
        name: name.trim(),
        kind: kind as SiteKind,
        contour: zone!,
        source: source.payload(),
      }),
    {
      fallback: "The site was not published. Try again.",
      onError: sourceWriteError,
      onSuccess: (site) => {
        setConfirmingPublish(false);
        router.push(siteHref(site.id));
      },
    },
  );

  const write = usePublishAction({
    check: () => {
      setAttempt((n) => n + 1);
      if (missing.length > 0) return false;
      create.setError(source.held);
      if (source.held !== null) return false;
      if (hasWarnings) {
        create.reset();
        setConfirmingPublish(true);
        return false;
      }
      return true;
    },
    write: () => void create.run(),
  });

  if (loading || !user) return <PageLoading />;

  return (
    <>
      <RecordShell
        title="New site"
        guideHref={`${GUIDE_ROUTES.records}#sites`}
        guideLabel="Sites guide"
        titleField={
          <SiteNameField value={name} onChange={setName} invalid={flagged && !name.trim()} form={formId} />
        }
        backFallback="/map"
        actions={{
          pinned: (
            <SiteWriteActions
              action={write}
              label="Publish site"
              busyLabel={PUBLISHING_LABEL}
              icon="publish"
              missing={missing}
              busy={create.loading}
              error={confirmingPublish ? null : create.error}
              form={formId}
            />
          ),
          below: <IncompleteFormAnnouncer attempt={attempt} missing={attempt > 0 ? missing : []} />,
        }}
        form={{
          id: formId,
          noValidate: true,
          onSubmit: (e) => {
            e.preventDefault();
            if (!create.loading) write.attempt();
          },
        }}
      >
        <PageColumns
          main={
            <SourcesRow count={1} invalid={flagged && source.missing.length > 0}>
              <SiteSourceEditor state={source} flagged={flagged} name={sourceName(0)} />
            </SourcesRow>
          }
          side={
            <>
              <SectionHeader
                name="location"
                concept="site_location"
                besideScroller
                slot={{
                  invalid: flagged && !zone,
                  content: (
                    <ZoneEditor
                      label="Contour"
                      history={history}
                      center={{ lat: viewState.latitude, lng: viewState.longitude, zoom: viewState.zoom }}
                      invalid={flagged && !zone}
                    />
                  ),
                }}
              />
              <SectionHeader
                name="details"
                concept="site_details"
                slot={{
                  invalid: flagged && !kind,
                  content: <SiteKindCard value={kind} onChange={setKind} invalid={flagged && !kind} />,
                }}
              />
            </>
          }
        />
      </RecordShell>
      {confirmingPublish && hasWarnings && (
        <ConfirmDialog
          title={
            hasOverlaps
              ? overlaps.length === 1
                ? "This contour overlaps an existing site"
                : `This contour overlaps ${overlaps.length} existing sites`
              : snapshotMismatchHeading(source.mismatchedSnapshots.length)
          }
          confirmLabel="Publish anyway"
          confirmAction="publish"
          busyLabel={PUBLISHING_LABEL}
          busy={create.loading}
          error={create.error}
          className="w-[min(34rem,calc(100vw-3rem))]"
          onConfirm={() => void create.run()}
          onCancel={() => {
            create.reset();
            setConfirmingPublish(false);
          }}
        >
          {hasOverlaps && (
            <>
              <p>
                Check that it is not the same place. A site inside another one, such as a position
                inside a base, is not a duplicate.
              </p>
              <ul className="space-y-1.5">
                {overlaps.map((overlap) => (
                  <li key={overlap.id}>
                    <Item
                      variant="compact"
                      {...siteItem(overlap)}
                      extra={[
                        `${percent(overlap.share_of_new_zone)} of your contour, ${percent(overlap.share_of_existing_zone)} of theirs`,
                      ]}
                      newTab
                    />
                  </li>
                ))}
              </ul>
            </>
          )}
          {hasSnapshotMismatches &&
            (hasOverlaps ? (
              <div className="space-y-2 border-t border-neutral-800 pt-3">
                <p className="text-xs font-medium text-neutral-300">
                  {snapshotMismatchHeading(source.mismatchedSnapshots.length)}
                </p>
                <SnapshotMismatchList mismatches={source.mismatchedSnapshots} />
              </div>
            ) : (
              <>
                <p>Check that you pasted the right archived copy before publishing.</p>
                <SnapshotMismatchList mismatches={source.mismatchedSnapshots} />
              </>
            ))}
        </ConfirmDialog>
      )}
    </>
  );
}
