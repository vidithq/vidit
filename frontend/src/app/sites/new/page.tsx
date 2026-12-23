"use client";

import { Suspense, useEffect, useId, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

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
import {
  WalkthroughCard,
  walkthroughSpotlightClass,
  type WalkthroughStep,
} from "@/components/ui/Walkthrough";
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
import { useWalkthrough } from "@/hooks/useWalkthrough";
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

type SiteTourTarget = "name" | "sources" | "location" | "details";

const SITE_TOUR_STEPS: readonly WalkthroughStep<SiteTourTarget>[] = [
  {
    target: "name",
    title: "Name the physical place",
    body: "Give the site a short factual name, such as the depot, base, or airfield it is. Only the site owner renames it later, and earlier names stay readable in History.",
  },
  {
    target: "sources",
    title: "File the first dated satellite source",
    body: "Upload imagery or paste a full provider permalink that reopens the capture at its UTC date, plus a plain note describing what the image shows.",
  },
  {
    target: "location",
    title: "Trace the contour on the map",
    body: "Draw a closed boundary polygon over the site. Vidit checks for overlaps with existing sites so analysts avoid duplicates, and earlier contours stay dashed in History.",
  },
  {
    target: "details",
    title: "Pick the site kind and publish",
    body: "Select what kind of place the site is, then click Publish site. Once published, any analyst can add newer satellite captures and link events with observed effects.",
  },
];

const SITE_TOUR_TARGETS = SITE_TOUR_STEPS.map((s) => s.target);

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
  return (
    <Suspense fallback={<PageLoading />}>
      <NewSitePageBody />
    </Suspense>
  );
}

function NewSitePageBody() {
  const formId = useId();
  const router = useRouter();
  const searchParams = useSearchParams();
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
  const sourcesRef = useRef<HTMLDivElement>(null);
  const locationRef = useRef<HTMLDivElement>(null);
  const detailsRef = useRef<HTMLDivElement>(null);
  const tourRequested = searchParams.get("tour") === "1";

  const tour = useWalkthrough({
    tourId: "site",
    userId: user?.id ?? null,
    targets: SITE_TOUR_TARGETS,
    autoOpen: !!user && !loading,
    requested: tourRequested,
    onClearRequest: () => router.replace("/sites/new", { scroll: false }),
  });

  useEffect(() => {
    if (tour.activeTarget === "sources") {
      sourcesRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (tour.activeTarget === "location") {
      locationRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    } else if (tour.activeTarget === "details") {
      detailsRef.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
    }
  }, [tour.activeTarget]);

  const renderTourCard = (target: SiteTourTarget) =>
    tour.activeStep !== null && tour.activeTarget === target ? (
      <WalkthroughCard
        steps={SITE_TOUR_STEPS}
        step={tour.activeStep}
        label="New site walkthrough"
        guideHref="/guide/records#sites"
        guideLabel="Read the Sites guide"
        onPrev={tour.prev}
        onNext={tour.next}
        onDismiss={tour.dismiss}
      />
    ) : null;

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
        guideHref="/guide/records#sites"
        guideLabel="Sites guide"
        titleField={
          <div className={walkthroughSpotlightClass(tour.activeTarget, "name")}>
            <SiteNameField value={name} onChange={setName} invalid={flagged && !name.trim()} form={formId} />
          </div>
        }
        panels={renderTourCard("name")}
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
            <div ref={sourcesRef} className="space-y-3">
              <div className={walkthroughSpotlightClass(tour.activeTarget, "sources")}>
                <SourcesRow count={1} invalid={flagged && source.missing.length > 0}>
                  <SiteSourceEditor state={source} flagged={flagged} name={sourceName(0)} />
                </SourcesRow>
              </div>
              {renderTourCard("sources")}
            </div>
          }
          side={
            <>
              <div ref={locationRef} className="space-y-3">
                <div className={walkthroughSpotlightClass(tour.activeTarget, "location")}>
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
                </div>
                {renderTourCard("location")}
              </div>
              <div ref={detailsRef} className="space-y-3">
                <div className={walkthroughSpotlightClass(tour.activeTarget, "details")}>
                  <SectionHeader
                    name="details"
                    concept="site_details"
                    slot={{
                      invalid: flagged && !kind,
                      content: <SiteKindCard value={kind} onChange={setKind} invalid={flagged && !kind} />,
                    }}
                  />
                </div>
                {renderTourCard("details")}
              </div>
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
