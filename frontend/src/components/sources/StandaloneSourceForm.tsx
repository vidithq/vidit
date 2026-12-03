"use client";

import { useEffect, useId, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { TriangleAlert } from "lucide-react";

import { eventItem, sourceItem } from "@/components/items";
import {
  PublishActions,
  PUBLISHING_LABEL,
  usePublishAction,
} from "@/components/records/PublishActions";
import { TitleField } from "@/components/records/TitleField";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
import { SourceEditor } from "@/components/sources/SourceEditor";
import { sourcesBlockWrite, sourceDraftUpdaters } from "@/components/sources/SourcesField";
import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { CountBadge } from "@/components/ui/CountBadge";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { Item } from "@/components/ui/Item";
import { PageShell } from "@/components/ui/PageShell";
import { Switch } from "@/components/ui/Switch";
import { WARNING_CALLOUT } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/cn";
import { missingSummary } from "@/lib/eventMeta";
import { countLabel, formatDate } from "@/lib/format";
import { profileHref, sourceHref, submitHref } from "@/lib/routes";
import {
  capturePositionInvalid,
  createStandaloneSource,
  deleteStandaloneSource,
  draftUrls,
  newSourceDraft,
  probeStandaloneSource,
  SOURCE_TITLE_MAX_LEN,
  sourceDraftFromStandalone,
  sourceFloor,
  sourcesChanged,
  sourceWriteError,
  standaloneCreatePayload,
  standaloneUpdatePayload,
  updateStandaloneSource,
  type SourceDraft,
  type SourceMatch,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import type { Tag } from "@/types";

const PROBE_DEBOUNCE_MS = 450;

/** The events an edit can publish a new version of, as the dialog holds them. */
interface PublishChoice {
  picked: string[];
  noteMissing: boolean;
}

/** Whether a save creates a version: it changes the content, which the graphic flag is not part
 *  of. Mirrors backend events/sources.py::SourceContent; change both. */
function changesContent(draft: SourceDraft, initial: StandaloneSourceDetail): boolean {
  return sourcesChanged([initial], [{ ...draft, isGraphic: initial.is_graphic }]);
}


function isProbeableUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export function StandaloneSourceForm({
  mode,
  initial,
}: {
  mode: "create" | "edit";
  initial?: StandaloneSourceDetail;
}) {
  const router = useRouter();
  const formId = useId();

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

  const probeUrls = useMemo(() => draftUrls(draft).filter(isProbeableUrl), [draft]);
  const stagedUploadId = draft.file?.state === "staged" ? draft.file.upload.id : null;

  const probeKey = useMemo(() => {
    if (mode !== "create") return null;
    if (probeUrls.length === 0 && !stagedUploadId) return null;
    return JSON.stringify({
      urls: probeUrls,
      upload_id: stagedUploadId,
    });
  }, [mode, probeUrls, stagedUploadId]);

  const [probeResult, setProbeResult] = useState<{
    key: string | null;
    matches: SourceMatch[];
  }>({ key: null, matches: [] });

  useDebouncedEffect(
    () => {
      if (!probeKey) return;
      const controller = new AbortController();
      probeStandaloneSource(
        {
          urls: probeUrls,
          upload_id: stagedUploadId,
        },
        controller.signal,
      )
        .then((res) => {
          if (controller.signal.aborted) return;
          setProbeResult({ key: probeKey, matches: res.matches ?? [] });
        })
        .catch(() => {});
      return () => controller.abort();
    },
    [probeKey],
    PROBE_DEBOUNCE_MS,
  );

  const duplicateMatches =
    mode === "create" && probeResult.key === probeKey ? probeResult.matches : [];

  const [publishing, setPublishing] = useState<PublishChoice | null>(null);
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
      onSuccess: (saved) => router.push(sourceHref(saved.id)),
    },
  );

  const remove = useMutation(() => deleteStandaloneSource(initial!.id), {
    fallback: "Failed to delete the source",
    onError: sourceWriteError,
    onSuccess: () => router.push(profileHref(initial?.owner.username ?? "")),
  });

  const changed = mode === "edit" && initial !== undefined && changesContent(draft, initial);
  const asksEvents = changed && initial!.citing_events.length > 0;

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
      setPublishing({
        picked: initial!.citing_events.map((event) => event.id),
        noteMissing: false,
      });
      return false;
    }
    return true;
  };

  const noteMissing = note.trim() === "" ? [{ label: "Version note" }] : [];

  const publishWithEvents = () => {
    if (!publishing || publishing.picked.length === 0) return;
    if (noteMissing.length > 0) {
      setPublishing({ ...publishing, noteMissing: true });
      return;
    }
    setPublishing(null);
    void save.run(publishing.picked);
  };

  const busy = save.loading || remove.loading;
  const graphicOnly =
    initial !== undefined &&
    draft.isGraphic !== initial.is_graphic &&
    !changesContent(draft, initial);
  const nextVersion =
    mode === "edit" && initial && initial.next_version_no !== initial.version_no && !graphicOnly
      ? initial.next_version_no
      : null;
  const publishLabel = nextVersion ? `Publish version ${nextVersion}` : "Publish changes";
  const asksNote = nextVersion !== null && changed && !asksEvents;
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
          <ConfirmButton
            icon
            label="Delete this source"
            disabled={busy || !initial.can_delete}
            title={
              !initial.can_delete
                ? "Remove this source from your events before deleting it."
                : undefined
            }
            onConfirm={() => {
              save.reset();
              return remove.run();
            }}
          />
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
  const writeError = save.error ?? remove.error;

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

          {duplicateMatches.length > 0 && (
            <section
              role="status"
              aria-live="polite"
              className={cn("space-y-3 rounded-md p-4 text-sm", WARNING_CALLOUT)}
            >
              <header className="flex items-start gap-2 text-amber-200">
                <TriangleAlert size={16} className="mt-0.5 shrink-0" />
                <div className="space-y-1">
                  <h2 className="text-sm font-medium">
                    {duplicateMatches.length === 1
                      ? "You already have 1 matching source"
                      : `You already have ${duplicateMatches.length} matching sources`}
                  </h2>
                  <p className="text-xs text-amber-200/80">
                    Check before publishing. Publishing is not blocked.
                  </p>
                </div>
              </header>
              <ul className="space-y-1">
                {duplicateMatches.map((match) => (
                  <li key={match.id}>
                    <Item
                      variant="compact"
                      {...sourceItem(match)}
                      extra={[match.match_reason]}
                      newTab
                    />
                  </li>
                ))}
              </ul>
            </section>
          )}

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
          <Dialog
            title="Publish to your events too?"
            onClose={() => setPublishing(null)}
            showClose={false}
            className="w-[min(34rem,calc(100vw-3rem))] space-y-4"
          >
            <p className="text-neutral-300">
              These published events cite this source. Each event you include gets a new version
              with the edited source, which asks for a new approval.
            </p>
            <div className="space-y-2">
              {initial.citing_events.map((event) => {
                const picked = publishing.picked.includes(event.id);
                const toggle = () =>
                  setPublishing({
                    ...publishing,
                    picked: picked
                      ? publishing.picked.filter((id) => id !== event.id)
                      : [...publishing.picked, event.id],
                  });
                return (
                  <Item
                    key={event.id}
                    variant="list"
                    {...eventItem(event)}
                    badge={undefined}
                    extra={[
                      `Cites version ${event.cited_version_no}`,
                      ...(event.approval_count > 0 ? [`Approved by ${event.approval_count}`] : []),
                    ]}
                    actions={
                      <Switch on={picked} onToggle={toggle} aria-label={`Include ${event.title}`} />
                    }
                    onSelect={toggle}
                    selectLabel={`Include ${event.title}`}
                    selected={picked}
                  />
                );
              })}
            </div>
            <VersionNotePanel
              note={note}
              setNote={(next) => {
                setNote(next);
                setPublishing({ ...publishing, noteMissing: false });
              }}
              onPublish={publishWithEvents}
              concept="source_version_note"
            />
            {publishing.noteMissing && <FieldError alert>Add a version note.</FieldError>}
            <div className="flex flex-wrap justify-end gap-2 max-sm:flex-col max-sm:items-end">
              <Button action="cancel" variant="ghost" onClick={() => setPublishing(null)}>
                Cancel
              </Button>
              <Button
                action="publish"
                variant="secondary"
                onClick={() => {
                  setPublishing(null);
                  void save.run();
                }}
              >
                Publish source only
              </Button>
              {publishing.picked.length > 0 && (
                <CountBadge count={noteMissing.length} label={missingSummary(noteMissing)}>
                  {(describedBy) => (
                    <Button
                      action="publish"
                      variant="primary"
                      aria-describedby={describedBy}
                      className={cn(noteMissing.length > 0 && "opacity-60")}
                      onClick={publishWithEvents}
                    >
                      Publish source and {countLabel(publishing.picked.length, "event")}
                    </Button>
                  )}
                </CountBadge>
              )}
            </div>
          </Dialog>
        )}
      </PageShell>
    </>
  );
}
