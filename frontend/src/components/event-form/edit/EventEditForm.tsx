"use client";

import { useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { ApiError } from "@/lib/api";

import { EventFormShell, useEventForm } from "@/components/event-form/EventFormFields";
import type { TaxonomyState } from "@/hooks/useTaxonomy";
import {
  PUBLISH_CONFIRM,
  PublishActions,
  PUBLISHING_LABEL,
  publishEventButton,
} from "@/components/records/PublishActions";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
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
import {
  CITING_ASK_NOTE,
  CITING_PAUSED,
  WRITE_FALLBACK,
  useEventWrite,
  type CitingPublishOverride,
} from "@/components/event-form/useEventWrite";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Pill } from "@/components/ui/Pill";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { TEXT_LINK } from "@/components/ui/styles";
import { CloseEventDialog, closeActionLabel } from "@/components/event/CloseEventDialog";
import {
  GeolocatorsByline,
  useDraftGeolocatorsByline,
} from "@/components/event/useGeolocatorsByline";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useDetectionsCount } from "@/contexts/DetectionsContext";
import {
  hasVersionChanges,
  saveVersion,
  type EventVersionFormState,
} from "@/lib/events";
import { countLabel } from "@/lib/format";
import { sourceHref } from "@/lib/routes";
import { nothingChangedMessage } from "@/lib/versions";
import {
  citedMatchDraft,
  fetchCitingEventsForDrafts,
  isForeignSource,
  modifiedOwnedSourceIds,
  sourceCitationLabel,
  sourceDisplayTitle,
  sourcesChanged,
  withSourcePublishEventIds,
  type CitingEvent,
  type SourceDraft,
  type StandaloneSourceListItem,
} from "@/lib/sources";
import type { EventDetail } from "@/types";

// Ties the pinned write buttons and the Title field to the form, which they sit outside of.
const EDIT_FORM_ID = "event-edit-form";

/**
 * The one edit form of an event, in two shapes, each a write of `POST /events/{id}/versions`.
 *
 * **Publish geolocation** (a `draft` row, version 0): the whole event is editable and
 * **Publish geolocation** applies the form and makes the row a geolocation at version 1, in one
 * request. The row as it stood stays readable as version 0. **Publish geolocation** counts the
 * publish requirements still missing, and the write takes a confirm, since publishing makes the
 * event public.
 *
 * **Publish version N** (a `geolocated` row): the same fields, and the write files the version it
 * supersedes. The first click asks for the optional note that travels with that version, in a
 * panel on the button, whose publish writes. A change to the Linked sites alone reads
 * **Publish changes** and files no version.
 *
 * Built like the create form: `EventShell`, `eventFormSlots`, `useEventForm`. State is seeded
 * from props (the form mounts after the row loaded), so the proof editor gets its
 * `initialContent` on first paint. Every write names the version the form was loaded at, so a
 * row that moved meanwhile answers a conflict instead of being overwritten.
 *
 * The actions block pins the writes (`PublishActions`), the error banner, and the close button.
 * The title section's byline manages the geolocators in place: on a published row each change
 * applies on click and never makes a version; on a detection the owner picks the co-geolocators
 * the publish invites.
 */
export function EventEditForm({
  geo,
  redirectTo,
  taxonomy,
  onDone,
  onCreditChanged,
  panels,
}: {
  geo: EventDetail;
  /** Where a save or a close lands, and the back fallback. */
  redirectTo: string;
  /** Shared taxonomy owned by a multi-row host (the review workspace), so switching drafts
   *  skips refetching conflicts and tags. */
  taxonomy?: TaxonomyState;
  /** Runs after a publish, version save, or close when the host owns navigation. */
  onDone?: () => void;
  /** Runs after the owner changes the geolocators, so the page rereads the row. */
  onCreditChanged?: () => void;
  panels?: ReactNode;
}) {
  const router = useRouter();
  const auth = useOptionalAuth();
  const currentUsername = auth?.user?.username ?? null;
  const { refresh: refreshDetectionCount } = useDetectionsCount();
  // Read off the row so the page and the form cannot disagree about the mode.
  const editingPublished = geo.status === "geolocated";
  const finish = onDone ?? (() => router.push(redirectTo));

  const form = useEventForm(geo, taxonomy);
  const draftCredit = useDraftGeolocatorsByline(geo.id);

  // Edit only: a publish files version 0, which keeps no note of its own.
  const [editNote, setEditNote] = useState("");
  const [closing, setClosing] = useState(false);
  const [confirmingWarnings, setConfirmingWarnings] = useState(false);
  const [confirmingDraftSources, setConfirmingDraftSources] = useState(false);
  const [lastGeoId, setLastGeoId] = useState(geo.id);
  const [citingPrompt, setCitingPrompt] = useState<{
    events: CitingEvent[];
    sourceIdsByEvent: Record<string, string[]>;
  } | null>(null);
  const [checkedSources, setCheckedSources] = useState<SourceDraft[] | null>(null);

  const versionState = (): EventVersionFormState => ({
    ...form.fields,
    sourcesMoved: sourcesChanged(geo.sources, form.fields.sources),
  });

  const versionChanged = editingPublished && hasVersionChanges(geo, versionState());
  const linksOnly = editingPublished && !versionChanged && form.siteLinks.changed;
  const ownerUsername = currentUsername ?? geo.owner.username;
  const slotMatches = useEventSourcesProbe({
    enabled: true,
    sources: form.fields.sources,
    currentUsername: ownerUsername,
    scopeKey: geo.id,
  });
  const snapshotMismatches = useMemo(
    () =>
      !editingPublished || versionChanged
        ? mismatchedArchiveSnapshots(form.fields.sources, { currentUsername: ownerUsername })
        : [],
    [editingPublished, versionChanged, form.fields.sources, ownerUsername],
  );
  const hasProbeMatches = (!editingPublished || versionChanged) && slotMatches.length > 0;
  const hasSnapshotMismatches = snapshotMismatches.length > 0;
  const hasWarnings = hasProbeMatches || hasSnapshotMismatches;
  if (confirmingWarnings && !hasWarnings) {
    setConfirmingWarnings(false);
  }
  const draftSourcesToPublish = useMemo(() => {
    if (editingPublished) return [];
    const seen = new Set<string>();
    const list: {
      id: string;
      title: string;
      eventCitationCount: number;
      caseCitationCount: number;
    }[] = [];
    for (const draft of form.fields.sources) {
      const stored = draft.stored;
      if (!stored || !stored.is_draft || stored.head_id !== null) continue;
      if (isForeignSource(stored, ownerUsername)) continue;
      if (seen.has(stored.id)) continue;
      seen.add(stored.id);
      const item = stored as Partial<StandaloneSourceListItem>;
      list.push({
        id: stored.id,
        title: draft.title.trim() || sourceDisplayTitle(stored),
        eventCitationCount: item.event_citation_count ?? 0,
        caseCitationCount: item.case_citation_count ?? 0,
      });
    }
    return list;
  }, [editingPublished, form.fields.sources, ownerUsername]);
  const modifiedOwned = modifiedOwnedSourceIds(form.fields.sources, geo.sources, currentUsername);
  const needsCitingCheck = modifiedOwned.length > 0 && checkedSources !== form.fields.sources;

  const checkCiting = async () => {
    const found = await fetchCitingEventsForDrafts(form.fields.sources, {
      storedSources: geo.sources,
      excludeEventId: geo.id,
      currentUsername,
    });
    if (found.events.length > 0) {
      setCitingPrompt(found);
      return true;
    }
    return false;
  };

  const save = (citing?: CitingPublishOverride) => {
    const base = form.publishInput(editingPublished ? undefined : draftCredit.invitees);
    const sources = citing
      ? withSourcePublishEventIds(base.sources, citing.pickedEventIds, citing.sourceIdsByEvent)
      : base.sources;
    const note = citing
      ? citing.pickedEventIds.length > 0 || editingPublished
        ? citing.note
        : undefined
      : editingPublished
        ? editNote
        : undefined;
    return saveVersion(geo.id, {
      ...base,
      sources,
      version_no: geo.version_no,
      ...(note !== undefined && { note }),
    });
  };

  // The write enforces the full floor on every click. A version asks for its note in a panel on
  // the button; a publish is public, so it arms and writes on the second click. The Linked sites
  // are no part of a version: a published row writes them first, since each link write is
  // idempotent and a retry after a refused version rewrites them; a publish writes them once the
  // row is published, and a refused link never holds it.
  const submit = useEventWrite(form, {
    post: async (override) => {
      if (!override?.warningsConfirmed && hasProbeMatches) {
        setConfirmingWarnings(true);
        return CITING_PAUSED;
      }
      if (!override?.citing && needsCitingCheck && (!editingPublished || versionChanged)) {
        if (await checkCiting()) {
          setConfirmingWarnings(false);
          return CITING_PAUSED;
        }
        setCheckedSources(form.fields.sources);
        if (!override?.warningsConfirmed && hasSnapshotMismatches) {
          setConfirmingWarnings(true);
          return CITING_PAUSED;
        }
        if (editingPublished && !override?.warningsConfirmed) {
          return CITING_ASK_NOTE;
        }
      }
      if (!override?.warningsConfirmed && hasSnapshotMismatches) {
        setConfirmingWarnings(true);
        return CITING_PAUSED;
      }
      if (
        !override?.draftConfirmed &&
        !override?.citing &&
        !editingPublished &&
        draftSourcesToPublish.length > 0
      ) {
        setConfirmingDraftSources(true);
        return CITING_PAUSED;
      }
      if (editingPublished) {
        await form.siteLinks.save(geo.id);
        return versionChanged ? save(override?.citing) : null;
      }
      const published = await save(override?.citing);
      await form.siteLinks.save(geo.id).catch(() => undefined);
      return published;
    },
    fallback: editingPublished ? WRITE_FALLBACK.version : WRITE_FALLBACK.publish,
    // The row may have moved under an open form, so `nothing_changed` prints the server's sentence
    // (it names the version actually compared against); the loaded number is only the fallback.
    // `version_limit` and `version_mismatch` keep the server's message.
    onError: (err) =>
      err instanceof ApiError && err.code === "nothing_changed"
        ? err.message || nothingChangedMessage(geo.version_no)
        : undefined,
    onSuccess: () => {
      setConfirmingWarnings(false);
      setConfirmingDraftSources(false);
      if (!editingPublished) {
        // The badge counts `draft` rows, which a publish removes.
        refreshDetectionCount();
      }
      finish();
    },
    confirm:
      editingPublished || draftSourcesToPublish.length > 0 || hasWarnings
        ? undefined
        : PUBLISH_CONFIRM,
    ask: versionChanged && !needsCitingCheck && !hasWarnings,
    // The server refuses the same edit with the same words.
    extraCheck: () =>
      editingPublished && !versionChanged && !form.siteLinks.changed
        ? nothingChangedMessage(geo.version_no)
        : null,
    beforeWrite: () => {
      if (hasProbeMatches) {
        setConfirmingWarnings(true);
        return false;
      }
      if (!needsCitingCheck && hasSnapshotMismatches) {
        setConfirmingWarnings(true);
        return false;
      }
      if (!needsCitingCheck && !editingPublished && draftSourcesToPublish.length > 0) {
        setConfirmingDraftSources(true);
        return false;
      }
      return true;
    },
  });

  if (geo.id !== lastGeoId) {
    setLastGeoId(geo.id);
    setEditNote("");
    setClosing(false);
    setConfirmingWarnings(false);
    setConfirmingDraftSources(false);
    setCitingPrompt(null);
    setCheckedSources(null);
    submit.reset();
  }

  const title = editingPublished ? "Edit geolocation" : "Publish draft";

  // The version the publish produces (live row N becomes N + 1). A change to the Linked sites alone
  // files no version.
  const publishLabel = linksOnly ? "Publish changes" : `Publish version ${geo.version_no + 1}`;

  const actions = (
    <PublishActions
      disabled={submit.busy}
      error={confirmingDraftSources || confirmingWarnings ? null : submit.error}
      help={editingPublished ? undefined : "action_publish"}
      buttons={[
        editingPublished
          ? {
              action: submit.action,
              label: publishLabel,
              busyLabel: PUBLISHING_LABEL,
              busy: submit.busy,
              variant: "primary",
              icon: "publish",
              form: EDIT_FORM_ID,
              ask: {
                label: "Version note",
                content: (
                  <VersionNotePanel
                    note={editNote}
                    setNote={setEditNote}
                    publishLabel={publishLabel}
                    onPublish={submit.action.confirmAsk}
                  />
                ),
              },
            }
          : { ...publishEventButton(submit, "Publish geolocation"), form: EDIT_FORM_ID },
      ]}
      trailing={
        <>
          {/* The close is destructive and asks first, so it shows as a red trash beside the
              write. */}
          <RemoveButton
            confirms
            label={closeActionLabel(geo.status)}
            onClick={() => setClosing(true)}
          />
          {closing && (
            <CloseEventDialog
              eventId={geo.id}
              status={geo.status}
              disabled={submit.busy}
              onCancel={() => setClosing(false)}
              onClosed={() => {
                if (geo.status === "draft") refreshDetectionCount();
                finish();
              }}
            />
          )}
        </>
      }
    />
  );

  const draftSourcesList =
    draftSourcesToPublish.length > 0 ? (
      <div className="space-y-1.5">
        <p className="text-xs font-medium text-neutral-300">
          Publishing this event also publishes{" "}
          {countLabel(draftSourcesToPublish.length, "draft source")} to version 1:
        </p>
        <ul className="space-y-1 text-xs">
          {draftSourcesToPublish.map((src) => {
            const hasCitations = src.eventCitationCount > 0 || src.caseCitationCount > 0;
            return (
              <li key={src.id} className="flex flex-wrap items-center gap-1.5">
                <Link href={sourceHref(src.id)} target="_blank" className={TEXT_LINK}>
                  {src.title}
                </Link>
                {hasCitations && (
                  <Pill tone="neutral">
                    {sourceCitationLabel(src.eventCitationCount, src.caseCitationCount)}
                  </Pill>
                )}
              </li>
            );
          })}
        </ul>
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

  return (
    <>
      <EventFormShell
        form={form}
        title={title}
        // Invitations go out on a geolocated row only, or with the publish. Mirrors backend
        // geolocator_credit._require_published; change both.
        byline={
          editingPublished ? (
            <GeolocatorsByline event={geo} onChanged={() => onCreditChanged?.()} />
          ) : (
            draftCredit.byline
          )
        }
        backFallback={redirectTo}
        actions={actions}
        panels={panels}
        formId={EDIT_FORM_ID}
        onSubmit={submit.action.attempt}
        fields={{ row: geo }}
      />
      {confirmingWarnings && hasProbeMatches && (
        <EventSourceMatchesDialog
          slotMatches={slotMatches}
          totalSources={form.fields.sources.length}
          currentUsername={ownerUsername}
          busy={submit.busy}
          error={submit.error}
          onCiteSlot={(draftKey, detail) => {
            form.set("sources")((prev) =>
              prev.map((d) =>
                d.key === draftKey ? citedMatchDraft(d, detail, ownerUsername) : d,
              ),
            );
          }}
          onConfirm={() => submit.commit({ warningsConfirmed: true, draftConfirmed: true })}
          onCancel={() => {
            submit.reset();
            setConfirmingWarnings(false);
          }}
        >
          {snapshotMismatchSection}
          {!editingPublished && draftSourcesList && (
            <div className="border-t border-neutral-800 pt-3">{draftSourcesList}</div>
          )}
        </EventSourceMatchesDialog>
      )}
      {confirmingWarnings && !hasProbeMatches && hasSnapshotMismatches && (
        <ConfirmDialog
          title={
            !editingPublished && draftSourcesList
              ? "Publish geolocation?"
              : snapshotMismatchHeading(snapshotMismatches.length)
          }
          confirmLabel="Publish anyway"
          confirmAction="publish"
          busyLabel={PUBLISHING_LABEL}
          busy={submit.busy}
          error={submit.error}
          className="w-[min(34rem,calc(100vw-3rem))]"
          onConfirm={() => submit.commit({ warningsConfirmed: true, draftConfirmed: true })}
          onCancel={() => {
            submit.reset();
            setConfirmingWarnings(false);
          }}
        >
          {!editingPublished && draftSourcesList ? (
            <>
              <p>The geolocation becomes public at version 1; later changes become versions.</p>
              {draftSourcesList}
              {snapshotMismatchSection}
            </>
          ) : (
            <>
              <p>Check that you pasted the right archived copy before publishing.</p>
              <SnapshotMismatchList mismatches={snapshotMismatches} />
            </>
          )}
          {editingPublished && versionChanged && (
            <div className="border-t border-neutral-800 pt-3">
              <VersionNotePanel
                note={editNote}
                setNote={setEditNote}
                onPublish={() => submit.commit({ warningsConfirmed: true, draftConfirmed: true })}
                autoFocus={false}
              />
            </div>
          )}
        </ConfirmDialog>
      )}
      {confirmingDraftSources && draftSourcesList && (
        <ConfirmDialog
          title="Publish geolocation?"
          confirmLabel="Publish"
          confirmAction="publish"
          busyLabel={PUBLISHING_LABEL}
          busy={submit.busy}
          error={submit.error}
          onConfirm={() => submit.commit({ warningsConfirmed: true, draftConfirmed: true })}
          onCancel={() => {
            submit.reset();
            setConfirmingDraftSources(false);
          }}
        >
          <p>The geolocation becomes public at version 1; later changes become versions.</p>
          {draftSourcesList}
        </ConfirmDialog>
      )}
      {citingPrompt && (
        <PublishCitingEventsDialog
          events={citingPrompt.events}
          note={editNote}
          setNote={setEditNote}
          title="Publish to your other events too?"
          description="Your other published events cite the edited source. Each event you include gets a new version with the edited source, which asks for a new approval."
          onlyLabel="Publish this event only"
          includeLabel={(count) => `Publish with ${countLabel(count, "other event")}`}
          onCancel={() => setCitingPrompt(null)}
          onPublishOnly={() => {
            const active = citingPrompt;
            setCitingPrompt(null);
            submit.commit({
              warningsConfirmed: true,
              draftConfirmed: true,
              citing: {
                pickedEventIds: [],
                sourceIdsByEvent: active.sourceIdsByEvent,
                note: editingPublished ? editNote : "",
              },
            });
          }}
          onPublishWithEvents={(pickedEventIds) => {
            const active = citingPrompt;
            setCitingPrompt(null);
            submit.commit({
              warningsConfirmed: true,
              draftConfirmed: true,
              citing: {
                pickedEventIds,
                sourceIdsByEvent: active.sourceIdsByEvent,
                note: editNote,
              },
            });
          }}
        >
          {!hasProbeMatches && snapshotMismatchSection}
          {draftSourcesList && (
            <div className="border-t border-neutral-800 pt-3">{draftSourcesList}</div>
          )}
        </PublishCitingEventsDialog>
      )}
    </>
  );
}
