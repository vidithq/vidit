"use client";

import { useEffect, useId, useMemo, useState } from "react";
import { useRouter } from "next/navigation";

import { caseItem, eventItem } from "@/components/items";
import {
  PublishActions,
  PUBLISHING_LABEL,
  usePublishAction,
} from "@/components/records/PublishActions";
import { TitleField } from "@/components/records/TitleField";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
import {
  mismatchedArchiveSnapshots,
  snapshotMismatchHeading,
  SnapshotMismatchList,
} from "@/components/sources/ArchivedCopies";
import { PublishCitingEventsDialog } from "@/components/sources/PublishCitingEventsDialog";
import { SourceEditor } from "@/components/sources/SourceEditor";
import {
  SourceProbeMatches,
  sourceProbeHeading,
  useSourceProbe,
} from "@/components/sources/SourceProbeMatches";
import { sourcesBlockWrite, sourceDraftUpdaters } from "@/components/sources/SourcesField";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { Item } from "@/components/ui/Item";
import { PageShell } from "@/components/ui/PageShell";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import { profileHref, sourceHref, submitHref } from "@/lib/routes";
import {
  capturePositionInvalid,
  createStandaloneSource,
  deleteStandaloneSource,
  newSourceDraft,
  SOURCE_TITLE_MAX_LEN,
  sourceContentChanged,
  sourceDraftFromStandalone,
  sourceFloor,
  sourceWriteError,
  standaloneCreatePayload,
  standaloneUpdatePayload,
  updateStandaloneSource,
  type SourceDraft,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import type { Tag } from "@/types";

export function StandaloneSourceForm({
  mode,
  initial,
}: {
  mode: "create" | "edit";
  initial?: StandaloneSourceDetail;
}) {
  const router = useRouter();
  const formId = useId();
  const auth = useOptionalAuth();
  const currentUsername = auth?.user?.username ?? initial?.owner.username ?? null;

  const [drafts, setDrafts] = useState<SourceDraft[]>(() => [
    initial ? sourceDraftFromStandalone(initial) : { ...newSourceDraft(), role: null },
  ]);
  const [tags, setTags] = useState<Tag[]>([]);
  const { data: suggestedTagsData } = useApiResource<Tag[]>("/tags/suggested");
  const suggestedTags = useMemo(() => suggestedTagsData ?? [], [suggestedTagsData]);

  useEffect(() => {
    let live = true;
    apiFetch<Tag[]>("/tags")
      .then((rows) => {
        if (live) setTags(rows);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const draft = drafts[0];
  const { update, pickFile, importLink } = useMemo(() => sourceDraftUpdaters(setDrafts, 1), []);

  const [linkInvalid, setLinkInvalid] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const missing = sourceFloor([draft]).missingLink ? [{ label: "A link or file" }] : [];

  const isDraft = mode === "edit" && Boolean(initial?.is_draft);
  const duplicateMatches = useSourceProbe({ enabled: mode === "create" || isDraft, draft });
  const snapshotMismatches = useMemo(() => mismatchedArchiveSnapshots([draft]), [draft]);
  const hasSnapshotMismatches = snapshotMismatches.length > 0;

  const [publishing, setPublishing] = useState(false);
  const [confirmingPublish, setConfirmingPublish] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [note, setNote] = useState("");

  const save = useMutation<StandaloneSourceDetail, [eventIds?: string[]]>(
    (eventIds) => {
      if (mode === "edit" && initial) {
        return updateStandaloneSource(initial.id, {
          ...standaloneUpdatePayload(draft, initial),
          ...(note.trim() && { version_note: note }),
          ...(eventIds && { publish_event_ids: eventIds }),
        });
      }
      return createStandaloneSource(standaloneCreatePayload(draft));
    },
    {
      fallback: mode === "edit" ? "Failed to publish the changes." : "Failed to publish the source.",
      onError: sourceWriteError,
      onSuccess: (saved) => {
        setConfirmingPublish(false);
        router.push(sourceHref(saved.id));
      },
    },
  );

  const remove = useMutation(() => deleteStandaloneSource(initial!.id), {
    fallback: "Failed to delete the source",
    onError: sourceWriteError,
    onSuccess: () => router.push(profileHref(initial?.owner.username ?? "")),
  });

  const changed = mode === "edit" && initial !== undefined && sourceContentChanged(initial, draft);
  const asksEvents = changed && initial!.citing_events.length > 0;
  const busy = save.loading || remove.loading;
  const ownerId = initial?.owner.id ?? null;
  const ownerBlockingEvents = useMemo(
    () =>
      mode === "edit" && initial && !initial.can_delete
        ? initial.cited_events.filter((ev) => ev.owner.id === ownerId)
        : [],
    [mode, initial, ownerId],
  );
  const ownerCases = useMemo(
    () =>
      mode === "edit" && initial
        ? initial.cited_cases.filter((c) => c.owner.id === ownerId)
        : [],
    [mode, initial, ownerId],
  );
  const otherCitedEvents = useMemo(
    () =>
      mode === "edit" && initial
        ? initial.cited_events.filter((ev) => ev.owner.id !== ownerId)
        : [],
    [mode, initial, ownerId],
  );
  const otherCitedCases = useMemo(
    () =>
      mode === "edit" && initial
        ? initial.cited_cases.filter((c) => c.owner.id !== ownerId)
        : [],
    [mode, initial, ownerId],
  );
  const hasDeleteImpact =
    ownerCases.length > 0 || otherCitedEvents.length > 0 || otherCitedCases.length > 0;
  const draftCitedEvents = useMemo(
    () =>
      isDraft && initial
        ? initial.cited_events.filter((ev) => ev.status === "draft")
        : [],
    [isDraft, initial],
  );
  const draftImpactEvents = useMemo(() => {
    if (!isDraft || !initial) return [];
    if (draftCitedEvents.length > 0 || initial.cited_cases.length > 0) return draftCitedEvents;
    return initial.cited_events;
  }, [isDraft, initial, draftCitedEvents]);
  const citingEventIds = useMemo(
    () => new Set((initial?.citing_events ?? []).map((ev) => ev.id)),
    [initial],
  );
  const extraDraftImpactEvents = useMemo(
    () => draftImpactEvents.filter((ev) => !citingEventIds.has(ev.id)),
    [draftImpactEvents, citingEventIds],
  );
  const showDraftImpact =
    isDraft &&
    initial !== undefined &&
    (draftImpactEvents.length > 0 || initial.cited_cases.length > 0);
  const draftImpactText =
    draftCitedEvents.length > 0 && (initial?.cited_cases.length ?? 0) > 0
      ? "Publishing moves this draft source to version 1. Citing draft events stay in draft, and citing cases follow version 1."
      : draftCitedEvents.length > 0
        ? "Publishing moves this draft source to version 1. Citing draft events stay in draft."
        : (initial?.cited_cases.length ?? 0) > 0
          ? "Publishing moves this draft source to version 1. Citing cases follow version 1."
          : "Publishing moves this draft source to version 1.";

  const hasPublishWarnings = duplicateMatches.length > 0 || hasSnapshotMismatches;
  const needsConfirmDialog = showDraftImpact || hasPublishWarnings;

  const check = (): boolean => {
    setValidationError(null);
    remove.reset();

    const blocked = sourcesBlockWrite([draft]);
    if (blocked) {
      setValidationError(blocked);
      return false;
    }

    if (missing.length > 0) {
      setAttempt((n) => n + 1);
      setLinkInvalid(true);
      setValidationError("Add at least one link or file.");
      return false;
    }

    if (capturePositionInvalid(draft)) {
      setValidationError("Enter valid capture coordinates, or clear both fields.");
      return false;
    }

    setLinkInvalid(false);
    if (asksEvents) {
      setPublishing(true);
      return false;
    }
    if (needsConfirmDialog) {
      save.reset();
      setConfirmingPublish(true);
      return false;
    }
    return true;
  };
  const graphicOnly =
    initial !== undefined &&
    draft.isGraphic !== initial.is_graphic &&
    !sourceContentChanged(initial, draft);
  const nextVersion =
    mode === "edit" &&
    initial &&
    !isDraft &&
    initial.next_version_no !== initial.version_no &&
    !graphicOnly
      ? initial.next_version_no
      : null;
  const publishLabel = isDraft
    ? "Publish source"
    : nextVersion
      ? `Publish version ${nextVersion}`
      : "Publish changes";
  const wantsVersionNote = nextVersion !== null && changed && !asksEvents;
  const asksNote = wantsVersionNote && !needsConfirmDialog;
  const publishAction = usePublishAction({ check, write: () => void save.run(), ask: asksNote });

  const stickyActions =
    mode === "edit" && initial ? (
      <PublishActions
        disabled={busy}
        buttons={[
          {
            action: publishAction,
            label: publishLabel,
            busyLabel: PUBLISHING_LABEL,
            busy: save.loading,
            variant: "primary",
            icon: "publish",
            missing,
            form: formId,
            ...(asksNote && {
              ask: {
                label: "Version note",
                content: (
                  <VersionNotePanel
                    note={note}
                    setNote={setNote}
                    publishLabel={publishLabel}
                    onPublish={publishAction.confirmAsk}
                  />
                ),
              },
            }),
          },
        ]}
        trailing={
          !initial.can_delete || hasDeleteImpact ? (
            <RemoveButton
              confirms
              label="Delete this source"
              disabled={busy}
              onClick={() => {
                save.reset();
                remove.reset();
                setConfirmingDelete(true);
              }}
            />
          ) : (
            <ConfirmButton
              icon
              label="Delete this source"
              disabled={busy}
              onConfirm={() => {
                save.reset();
                return remove.run();
              }}
            />
          )
        }
      />
    ) : (
      <PublishActions
        disabled={busy}
        buttons={[
          {
            action: publishAction,
            label: "Publish source",
            busyLabel: PUBLISHING_LABEL,
            busy: save.loading,
            variant: "primary",
            icon: "publish",
            missing,
            form: formId,
          },
        ]}
      />
    );

  const pageTitle = mode === "edit" ? "Edit source" : "New source";
  const writeError =
    (confirmingPublish ? null : save.error) ?? (confirmingDelete ? null : remove.error);

  return (
    <>
      <title>{`${pageTitle} on Vidit`}</title>
      <PageShell
        column="reading"
        back
        backFallback={initial ? sourceHref(initial.id) : submitHref()}
        title={pageTitle}
        titleField={
          <TitleField
            value={draft.title}
            onChange={(title) => {
              if (validationError) setValidationError(null);
              update(draft.key)({ title });
            }}
            form={formId}
            label="Source title"
            placeholder="Source title (optional), e.g. Drone footage of the strike"
            concept={null}
            required={false}
            maxLength={SOURCE_TITLE_MAX_LEN}
          />
        }
        stickyActions={stickyActions}
      >
        <form
          id={formId}
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy) publishAction.attempt();
          }}
          noValidate
          className="space-y-4"
        >
          {writeError && <ErrorNotice error={writeError} />}
          {validationError && <FieldError alert>{validationError}</FieldError>}
          <IncompleteFormAnnouncer attempt={attempt} missing={attempt > 0 ? missing.map((m) => m.label) : []} />

          <SourceEditor
            draft={draft}
            index={0}
            wide
            variant="standalone"
            name="Source"
            hideTitleField
            update={(patch) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              update(draft.key)(patch);
            }}
            onPickFile={(file) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              void pickFile(draft.key)(file);
            }}
            onImportLink={(post) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              void importLink(draft.key)(post);
            }}
            tags={tags}
            setTags={setTags}
            suggestedTags={suggestedTags}
            invalid={{ link: linkInvalid }}
          />
        </form>
        {publishing && initial && (
          <PublishCitingEventsDialog
            events={initial.citing_events}
            note={note}
            setNote={setNote}
            onCancel={() => setPublishing(false)}
            onPublishOnly={() => {
              setPublishing(false);
              void save.run();
            }}
            onPublishWithEvents={(pickedEventIds) => {
              setPublishing(false);
              void save.run(pickedEventIds);
            }}
          >
            {showDraftImpact && (
              <div className="space-y-2 border-t border-neutral-800 pt-3">
                <p className="text-neutral-300">{draftImpactText}</p>
                {(extraDraftImpactEvents.length > 0 || initial.cited_cases.length > 0) && (
                  <ul className="space-y-1">
                    {extraDraftImpactEvents.map((ev) => (
                      <li key={ev.id}>
                        <Item variant="compact" {...eventItem(ev)} newTab />
                      </li>
                    ))}
                    {initial.cited_cases.map((c) => (
                      <li key={c.id}>
                        <Item variant="compact" {...caseItem(c)} newTab />
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {duplicateMatches.length > 0 && (
              <div className="space-y-2 border-t border-neutral-800 pt-3">
                <p className="text-xs font-medium text-neutral-300">
                  {sourceProbeHeading(duplicateMatches, currentUsername)}
                </p>
                <SourceProbeMatches matches={duplicateMatches} currentUsername={currentUsername} />
              </div>
            )}
            {hasSnapshotMismatches && (
              <div className="space-y-2 border-t border-neutral-800 pt-3">
                <p className="text-xs font-medium text-neutral-300">
                  {snapshotMismatchHeading(snapshotMismatches.length)}
                </p>
                <SnapshotMismatchList mismatches={snapshotMismatches} />
              </div>
            )}
          </PublishCitingEventsDialog>
        )}
        {confirmingPublish && needsConfirmDialog && (
          <ConfirmDialog
            title={
              showDraftImpact
                ? "Publish this draft source?"
                : duplicateMatches.length > 0
                  ? sourceProbeHeading(duplicateMatches, currentUsername)
                  : snapshotMismatchHeading(snapshotMismatches.length)
            }
            confirmLabel={hasPublishWarnings ? "Publish anyway" : "Publish source"}
            confirmAction="publish"
            busyLabel={PUBLISHING_LABEL}
            busy={save.loading}
            error={save.error}
            className={
              hasPublishWarnings ? "w-[min(32rem,calc(100vw-3rem))]" : undefined
            }
            onConfirm={() => void save.run()}
            onCancel={() => {
              save.reset();
              setConfirmingPublish(false);
            }}
          >
            {showDraftImpact && initial && (
              <>
                <p>{draftImpactText}</p>
                <ul className="space-y-1">
                  {draftImpactEvents.map((ev) => (
                    <li key={ev.id}>
                      <Item variant="compact" {...eventItem(ev)} newTab />
                    </li>
                  ))}
                  {initial.cited_cases.map((c) => (
                    <li key={c.id}>
                      <Item variant="compact" {...caseItem(c)} newTab />
                    </li>
                  ))}
                </ul>
              </>
            )}
            {duplicateMatches.length > 0 &&
              (showDraftImpact ? (
                <div className="space-y-2 border-t border-neutral-800 pt-3">
                  <p className="text-xs font-medium text-neutral-300">
                    {sourceProbeHeading(duplicateMatches, currentUsername)}
                  </p>
                  <SourceProbeMatches
                    matches={duplicateMatches}
                    currentUsername={currentUsername}
                  />
                </div>
              ) : (
                <>
                  <p>Review these matching sources before publishing.</p>
                  <SourceProbeMatches
                    matches={duplicateMatches}
                    currentUsername={currentUsername}
                  />
                </>
              ))}
            {hasSnapshotMismatches &&
              (showDraftImpact || duplicateMatches.length > 0 ? (
                <div className="space-y-2 border-t border-neutral-800 pt-3">
                  <p className="text-xs font-medium text-neutral-300">
                    {snapshotMismatchHeading(snapshotMismatches.length)}
                  </p>
                  <SnapshotMismatchList mismatches={snapshotMismatches} />
                </div>
              ) : (
                <>
                  <p>Check that you pasted the right archived copy before publishing.</p>
                  <SnapshotMismatchList mismatches={snapshotMismatches} />
                </>
              ))}
            {wantsVersionNote && (
              <div className="border-t border-neutral-800 pt-3">
                <VersionNotePanel
                  note={note}
                  setNote={setNote}
                  onPublish={() => void save.run()}
                  autoFocus={false}
                />
              </div>
            )}
          </ConfirmDialog>
        )}
        {confirmingDelete && initial && !initial.can_delete && (
          <Dialog
            title="Cannot delete this source"
            onClose={() => setConfirmingDelete(false)}
            className="space-y-3"
          >
            <p className="text-neutral-400">
              Remove this source from your events before deleting it.
            </p>
            {ownerBlockingEvents.length > 0 && (
              <ul className="space-y-1">
                {ownerBlockingEvents.map((ev) => (
                  <li key={ev.id}>
                    <Item variant="compact" {...eventItem(ev)} newTab />
                  </li>
                ))}
              </ul>
            )}
          </Dialog>
        )}
        {confirmingDelete && initial && initial.can_delete && (
          <ConfirmDialog
            title="Delete this source"
            confirmLabel="Delete this source"
            confirmAction="delete"
            busyLabel="Deleting…"
            busy={remove.loading}
            error={remove.error}
            tone="danger"
            onConfirm={() => void remove.run()}
            onCancel={() => {
              remove.reset();
              setConfirmingDelete(false);
            }}
          >
            <p>Deleting removes this source and its versions from your sources.</p>
            {ownerCases.length > 0 && (
              <div className="space-y-1">
                <p className="text-xs font-medium text-neutral-300">
                  Removed from your {ownerCases.length === 1 ? "case" : "cases"}:
                </p>
                <ul className="space-y-1">
                  {ownerCases.map((c) => (
                    <li key={c.id}>
                      <Item variant="compact" {...caseItem(c)} newTab />
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {(otherCitedEvents.length > 0 || otherCitedCases.length > 0) && (
              <div className="space-y-1">
                <p className="text-xs font-medium text-neutral-300">
                  Other analysts keep their own copy (nothing breaks):
                </p>
                <ul className="space-y-1">
                  {otherCitedEvents.map((ev) => (
                    <li key={ev.id}>
                      <Item variant="compact" {...eventItem(ev)} newTab />
                    </li>
                  ))}
                  {otherCitedCases.map((c) => (
                    <li key={c.id}>
                      <Item variant="compact" {...caseItem(c)} newTab />
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </ConfirmDialog>
        )}
      </PageShell>
    </>
  );
}
