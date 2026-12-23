"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { useStoredDraft } from "@/hooks/useStoredDraft";
import { useWalkthrough } from "@/hooks/useWalkthrough";
import { cn } from "@/lib/cn";
import { createEvent } from "@/lib/events";
import { countLabel } from "@/lib/format";
import { consumeSubmitHandoff } from "@/lib/osaHandoff";
import {
  citedMatchDraft,
  draftUrls,
  fetchCitingEventsForDrafts,
  modifiedOwnedSourceIds,
  withSourcePublishEventIds,
  type CitingEvent,
} from "@/lib/sources";
import { Callout } from "@/components/ui/Callout";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { WalkthroughCard, type WalkthroughStep } from "@/components/ui/Walkthrough";
import type { EventTourTarget } from "@/components/event/EventLayout";
import { FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";
import { ImportArchivePanel } from "@/components/event-form/ImportArchivePanel";
import { ImportPostPanel } from "@/components/event-form/ImportPostPanel";
import type { ImportShell } from "@/components/event-form/importShell";
import { SubmitChooser } from "@/components/event-form/SubmitChooser";
import { OsaImportCard } from "@/components/osa/OsaImportCard";
import { EventFormShell, useEventForm } from "@/components/event-form/EventFormFields";
import {
  PUBLISH_CONFIRM,
  PublishActions,
  PUBLISHING_LABEL,
} from "@/components/records/PublishActions";
import {
  CITING_PAUSED,
  WRITE_FALLBACK,
  useEventWrite,
} from "@/components/event-form/useEventWrite";
import {
  mismatchedArchiveSnapshots,
  snapshotMismatchHeading,
  SnapshotMismatchList,
} from "@/components/sources/ArchivedCopies";
import { PublishCitingEventsDialog } from "@/components/sources/PublishCitingEventsDialog";
import {
  EventSourceMatchesDialog,
  useEventSourcesProbe,
} from "@/components/sources/SourceProbeMatches";
import { useDraftGeolocatorsByline } from "@/components/event/useGeolocatorsByline";
import {
  DuplicateMatchesList,
  duplicateMatchesHeading,
  useDuplicateProbe,
} from "@/components/event-form/fields/DuplicateProbe";
import { eventHref, submitHref, type SubmitMode } from "@/lib/routes";

// The page's paths, differing only in where the work starts: `single` is one geolocation by hand,
// `xpost` reads one of your own X posts into a detection you review, `bulk` backfills an
// archive, `osa` uploads an OSA JSON or ZIP file.
const MODES: readonly SubmitMode[] = ["single", "xpost", "bulk", "osa"];

const SUBMIT_TOUR_STEPS: readonly WalkthroughStep<EventTourTarget>[] = [
  {
    target: "sources",
    title: "Add and archive your source",
    body: "Upload the raw footage or attach an existing source, paste every public URL where it appeared (never your own geolocation post), and click Archive to store a Wayback, archive.today, or Ghostarchive copy.",
  },
  {
    target: "location",
    title: "Place the subject coordinates",
    body: "Enter decimal degrees (latitude then longitude) or click the map on the ground location the footage shows, not where the camera stood.",
  },
  {
    target: "details",
    title: "Set date, conflict, and tags",
    body: "Record the event date (UTC) only when established by the footage, pick the armed conflict, add searchable tags, and optionally link a Site with the observed effect.",
  },
  {
    target: "proof",
    title: "Attach your proof and publish",
    body: "Add an annotated comparison image and a short matching explanation showing fixed landmarks, then click Publish geolocation twice at the top right to confirm version 1.",
  },
];

const SUBMIT_TOUR_TARGETS = SUBMIT_TOUR_STEPS.map((s) => s.target);

/** The path the `mode` query names; `null` is the chooser. */
function modeFrom(params: URLSearchParams): SubmitMode | null {
  return MODES.find((m) => m === params.get("mode")) ?? null;
}

export default function SubmitPage() {
  // `useSearchParams` opts out of static prerender, so Next requires a Suspense boundary.
  return (
    <Suspense fallback={<PageLoading />}>
      <SubmitForm />
    </Suspense>
  );
}

function SubmitForm() {
  const { user, loading: authLoading } = useRequireAuth();
  const router = useRouter();
  const searchParams = useSearchParams();

  const mode = modeFrom(searchParams);
  const tourRequested = searchParams.get("tour") === "1";
  // Whether the entry under this one in the history is the chooser: the path was opened from it
  // on this page. Back then walks back to it, and otherwise opens it.
  const fromChooser = useRef(false);
  const lastMode = useRef(mode);
  useEffect(() => {
    fromChooser.current = mode !== null && lastMode.current === null;
    lastMode.current = mode;
  }, [mode]);

  // Every field the publish path fills, empty. A publish clicked while its floor is short
  // outlines the missing fields red.
  const form = useEventForm();
  // Above the shells with the draft: the picks survive a trip through the chooser.
  const geolocators = useDraftGeolocatorsByline();

  // The draft, the picks included, also survives a reload: it is stored in the browser for the
  // signed-in analyst, and a publish drops it.
  const draft = useMemo(
    () => ({ form: form.draft, geolocators: geolocators.picks }),
    [form.draft, geolocators.picks]
  );
  const stored = useStoredDraft(user ? `submit:${user.id}` : null, draft, (restored) => {
    form.restoreDraft(restored.form);
    geolocators.setPicks(restored.geolocators);
  });

  const [handoffNotice, setHandoffNotice] = useState<{ label: string; warnings: string[] } | null>(
    null,
  );
  useEffect(() => {
    if (mode !== "single" || !stored.ready) return;
    let active = true;
    void Promise.resolve().then(() => {
      if (!active) return;
      const handoff = consumeSubmitHandoff();
      if (!handoff) return;
      form.restoreDraft(handoff.draft);
      setHandoffNotice({ label: handoff.label, warnings: handoff.warnings });
    });
    return () => {
      active = false;
    };
    // Only consume a pending handoff when entering `single` once the stored draft settles.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, stored.ready]);

  const [confirmingWarnings, setConfirmingWarnings] = useState(false);
  const [citingPrompt, setCitingPrompt] = useState<{
    events: CitingEvent[];
    sourceIdsByEvent: Record<string, string[]>;
  } | null>(null);
  const [citingNote, setCitingNote] = useState("");

  const slotMatches = useEventSourcesProbe({
    enabled: mode === "single",
    sources: form.fields.sources,
    currentUsername: user?.username ?? null,
  });
  const duplicateHits = useDuplicateProbe({
    enabled: mode === "single",
    lat: form.fields.lat,
    lng: form.fields.lng,
    sourceUrl: form.fields.sources.flatMap(draftUrls)[0] ?? "",
    eventDate: form.fields.eventDate,
  });
  const snapshotMismatches = useMemo(
    () =>
      mode === "single"
        ? mismatchedArchiveSnapshots(form.fields.sources, {
            currentUsername: user?.username ?? null,
          })
        : [],
    [mode, form.fields.sources, user],
  );
  const hasSourceMatches = mode === "single" && slotMatches.length > 0;
  const hasDuplicateHits = mode === "single" && duplicateHits.length > 0;
  const hasSnapshotMismatches = mode === "single" && snapshotMismatches.length > 0;
  const hasWarnings = hasSourceMatches || hasDuplicateHits || hasSnapshotMismatches;
  const hasModifiedOwned = Boolean(
    user && modifiedOwnedSourceIds(form.fields.sources, [], user.username).length > 0,
  );
  if (confirmingWarnings && !hasWarnings) {
    setConfirmingWarnings(false);
  }

  const checkCiting = async () => {
    if (!hasModifiedOwned || !user) {
      return false;
    }
    const found = await fetchCitingEventsForDrafts(form.fields.sources, {
      currentUsername: user.username,
    });
    if (found.events.length > 0) {
      setCitingPrompt(found);
      return true;
    }
    return false;
  };

  // Publishing is public, so the button arms on a first click and writes on the second.
  const publication = useEventWrite(form, {
    post: async (override) => {
      if (!override?.warningsConfirmed && hasSourceMatches) {
        setConfirmingWarnings(true);
        return CITING_PAUSED;
      }
      if (!override?.citing && (await checkCiting())) {
        setConfirmingWarnings(false);
        return CITING_PAUSED;
      }
      if (!override?.warningsConfirmed && hasWarnings) {
        setConfirmingWarnings(true);
        return CITING_PAUSED;
      }
      const base = form.publishInput(geolocators.invitees);
      const citing = override?.citing;
      const sources = citing
        ? withSourcePublishEventIds(base.sources, citing.pickedEventIds, citing.sourceIdsByEvent)
        : base.sources;
      const note = citing && citing.pickedEventIds.length > 0 ? citing.note : undefined;
      const created = await createEvent({
        ...base,
        sources,
        ...(note !== undefined && { note }),
      });
      // The event is published: a refused link must not hold the redirect, or a retry would
      // publish it twice. The event page lists the links that hold.
      await form.siteLinks.save(created.id).catch(() => undefined);
      return created;
    },
    fallback: WRITE_FALLBACK.publish,
    onSuccess: (result) => {
      setConfirmingWarnings(false);
      stored.clear();
      router.push(eventHref(result.id));
    },
    confirm: hasWarnings ? undefined : PUBLISH_CONFIRM,
    beforeWrite: () => {
      if (hasSourceMatches) {
        setConfirmingWarnings(true);
        return false;
      }
      if (!hasModifiedOwned && hasWarnings) {
        setConfirmingWarnings(true);
        return false;
      }
      return true;
    },
  });

  const submitTour = useWalkthrough({
    tourId: "submit",
    userId: user?.id ?? null,
    targets: SUBMIT_TOUR_TARGETS,
    autoOpen: mode === "single" && stored.ready && !handoffNotice && !form.fields.title,
    requested: mode === "single" && tourRequested,
    onClearRequest: () => router.replace(submitHref("single"), { scroll: false }),
  });

  if (authLoading || !user || !stored.ready) {
    return <PageLoading />;
  }

  // The page's sticky actions: the publish button counting the conditions it still misses, then
  // the banner.
  const actions = (
    <PublishActions
      action={publication.action}
      label="Publish geolocation"
      busy={publication.busy}
      missing={publication.missing}
      error={confirmingWarnings ? null : publication.error}
      help="action_submit"
    />
  );

  // A path's back arrow returns to the chooser.
  const backToChooser = () => (fromChooser.current ? router.back() : router.push(submitHref()));

  // The draft lives in `form`, above both shells, so it survives a trip through the chooser: the
  // fields reseed from it when the form opens again.
  if (mode === "single") {
    const handoffPanels = handoffNotice ? (
      <div className="space-y-2">
        <div
          role="status"
          className={cn(FORM_SUCCESS_BANNER, "flex items-center justify-between gap-3")}
        >
          <span>{handoffNotice.label}</span>
          <RemoveButton label="Dismiss notice" onClick={() => setHandoffNotice(null)} />
        </div>
        {handoffNotice.warnings.length > 0 && (
          <Callout as="ul" className="list-disc space-y-1 rounded-md py-2.5 pl-7 pr-3 text-xs">
            {handoffNotice.warnings.map((warning, i) => (
              <li key={i}>{warning}</li>
            ))}
          </Callout>
        )}
      </div>
    ) : undefined;

    const duplicateSection = hasDuplicateHits ? (
      <div className="space-y-2 border-t border-neutral-800 pt-3">
        <p className="text-xs font-medium text-neutral-300">
          {duplicateMatchesHeading(duplicateHits.length)}
        </p>
        <p className="text-xs text-neutral-400">
          Same area and matching source or event date.
        </p>
        <DuplicateMatchesList hits={duplicateHits} />
      </div>
    ) : null;

    const snapshotMismatchSection = hasSnapshotMismatches ? (
      <div className="space-y-2 border-t border-neutral-800 pt-3">
        <p className="text-xs font-medium text-neutral-300">
          {snapshotMismatchHeading(snapshotMismatches.length)}
        </p>
        <SnapshotMismatchList mismatches={snapshotMismatches} />
      </div>
    ) : null;

    const submitSpotlight =
      submitTour.activeStep !== null && submitTour.activeTarget !== null
        ? {
            activeTarget: submitTour.activeTarget,
            card: (
              <WalkthroughCard
                steps={SUBMIT_TOUR_STEPS}
                step={submitTour.activeStep}
                label="Submit walkthrough"
                guideHref="/guide/submit"
                guideLabel="Read the full submit guide"
                onPrev={submitTour.prev}
                onNext={submitTour.next}
                onDismiss={submitTour.dismiss}
              />
            ),
          }
        : undefined;

    // No `onSubmit`: the publishes are explicit buttons, and one clicked while its floor is short
    // flags the missing fields red.
    return (
      <>
        <EventFormShell
          form={form}
          title="Submit"
          guideHref="/guide/submit"
          guideLabel="Publish geolocation guide"
          byline={geolocators.byline}
          onBack={backToChooser}
          actions={actions}
          panels={handoffPanels}
          spotlight={submitSpotlight}
        />
        {confirmingWarnings && hasSourceMatches && (
          <EventSourceMatchesDialog
            slotMatches={slotMatches}
            totalSources={form.fields.sources.length}
            currentUsername={user.username}
            busy={publication.busy}
            error={publication.error}
            onCiteSlot={(draftKey, detail) => {
              form.set("sources")((prev) =>
                prev.map((d) =>
                  d.key === draftKey ? citedMatchDraft(d, detail, user.username) : d,
                ),
              );
            }}
            onConfirm={() => publication.commit({ warningsConfirmed: true })}
            onCancel={() => {
              publication.reset();
              setConfirmingWarnings(false);
            }}
          >
            {duplicateSection}
            {snapshotMismatchSection}
          </EventSourceMatchesDialog>
        )}
        {confirmingWarnings && !hasSourceMatches && (hasDuplicateHits || hasSnapshotMismatches) && (
          <ConfirmDialog
            title={
              hasDuplicateHits
                ? duplicateMatchesHeading(duplicateHits.length)
                : snapshotMismatchHeading(snapshotMismatches.length)
            }
            confirmLabel="Publish anyway"
            confirmAction="publish"
            busyLabel={PUBLISHING_LABEL}
            busy={publication.busy}
            error={publication.error}
            className="w-[min(34rem,calc(100vw-3rem))]"
            onConfirm={() => publication.commit({ warningsConfirmed: true })}
            onCancel={() => {
              publication.reset();
              setConfirmingWarnings(false);
            }}
          >
            {hasDuplicateHits && (
              <>
                <p>Same area and matching source or event date. Check before publishing.</p>
                <DuplicateMatchesList hits={duplicateHits} />
              </>
            )}
            {hasSnapshotMismatches &&
              (hasDuplicateHits ? (
                snapshotMismatchSection
              ) : (
                <>
                  <p>Check that you pasted the right archived copy before publishing.</p>
                  <SnapshotMismatchList mismatches={snapshotMismatches} />
                </>
              ))}
          </ConfirmDialog>
        )}
        {citingPrompt && (
          <PublishCitingEventsDialog
            events={citingPrompt.events}
            note={citingNote}
            setNote={setCitingNote}
            title="Publish to your other events too?"
            description="Your other published events cite the edited source. Each event you include gets a new version with the edited source, which asks for a new approval."
            onlyLabel="Publish this event only"
            includeLabel={(count) => `Publish with ${countLabel(count, "other event")}`}
            onCancel={() => setCitingPrompt(null)}
            onPublishOnly={() => {
              const active = citingPrompt;
              setCitingPrompt(null);
              publication.commit({
                warningsConfirmed: true,
                citing: {
                  pickedEventIds: [],
                  sourceIdsByEvent: active.sourceIdsByEvent,
                  note: "",
                },
              });
            }}
            onPublishWithEvents={(pickedEventIds) => {
              const active = citingPrompt;
              setCitingPrompt(null);
              publication.commit({
                warningsConfirmed: true,
                citing: {
                  pickedEventIds,
                  sourceIdsByEvent: active.sourceIdsByEvent,
                  note: citingNote,
                },
              });
            }}
          >
            {!hasSourceMatches && duplicateSection}
            {!hasSourceMatches && snapshotMismatchSection}
          </PublishCitingEventsDialog>
        )}
      </>
    );
  }

  const importGuideHref =
    mode === "osa" ? "/import#osa" : mode === "bulk" ? "/import#archive" : "/import#paste";
  // All import entries take the chooser's shell, their submit pinned like the form's publishes.
  const importShell: ImportShell = ({ actions, body, column }) => (
    <PageShell
      title="Submit"
      guideHref={importGuideHref}
      guideLabel="Import guide"
      column={column}
      back
      onBack={backToChooser}
      stickyActions={actions}
    >
      {body}
    </PageShell>
  );
  if (mode === "xpost") return <ImportPostPanel username={user.username} shell={importShell} />;
  if (mode === "bulk") return <ImportArchivePanel username={user.username} shell={importShell} />;
  if (mode === "osa") return <OsaImportCard username={user.username} shell={importShell} />;

  return (
    <PageShell
      title="Submit"
      guideHref="/guide/tour#bringing-your-work-in"
      guideLabel="Bringing your work in guide"
      column="wide"
    >
      <SubmitChooser />
    </PageShell>
  );
}
