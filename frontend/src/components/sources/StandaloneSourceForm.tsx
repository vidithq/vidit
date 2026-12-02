"use client";

import { useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { TriangleAlert } from "lucide-react";

import { sourceItem } from "@/components/items";
import {
  PublishActions,
  SAVING_LABEL,
  usePublishAction,
} from "@/components/records/PublishActions";
import { TitleField } from "@/components/records/TitleField";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
import { SourceEditor } from "@/components/sources/SourceEditor";
import { sourcesBlockWrite, sourceDraftUpdaters } from "@/components/sources/SourcesField";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { Dialog } from "@/components/ui/Dialog";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { PageShell } from "@/components/ui/PageShell";
import { ToggleRow } from "@/components/ui/ToggleRow";
import { WARNING_CALLOUT } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/cn";
import { countLabel, formatDate } from "@/lib/format";
import { profileHref, sourceHref, submitHref } from "@/lib/routes";
import {
  capturePositionInvalid,
  createStandaloneSource,
  deleteStandaloneSource,
  draftUrls,
  holdsFile,
  newSourceDraft,
  probeStandaloneSource,
  SOURCE_TITLE_MAX_LEN,
  sourceDraftFromStandalone,
  sourcesChanged,
  sourceWriteError,
  standaloneCreatePayload,
  standaloneUpdatePayload,
  updateStandaloneSource,
  type SourceDraft,
  type SourceMatchingCopy,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import type { Tag } from "@/types";

const PROBE_DEBOUNCE_MS = 450;

type MovableEvent = StandaloneSourceDetail["movable_events"][number];

/** The events a save can move to the current version, as the move dialog holds them. */
interface MoveChoice {
  picked: string[];
  note: string;
  noteMissing: boolean;
}

/** Whether a save creates a version: it changes the content, which the graphic flag is not part
 *  of. Mirrors backend events/sources.py::SourceContent; change both. */
function changesContent(draft: SourceDraft, initial: StandaloneSourceDetail): boolean {
  return sourcesChanged([initial], [{ ...draft, isGraphic: initial.is_graphic }]);
}

function movableDescription(event: MovableEvent): string {
  return [
    event.occurred_date ? formatDate(event.occurred_date) : null,
    event.approval_count > 0 ? `approved by ${event.approval_count}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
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
    matches: SourceMatchingCopy[];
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

  const [moving, setMoving] = useState<MoveChoice | null>(null);

  const save = useMutation<StandaloneSourceDetail, [move?: { ids: string[]; note: string }]>(
    (move) => {
      if (mode === "edit" && initial) {
        return updateStandaloneSource(initial.id, {
          ...standaloneUpdatePayload(draft, initial),
          ...(move && { move_event_ids: move.ids, version_note: move.note }),
        });
      }
      return createStandaloneSource(standaloneCreatePayload(draft));
    },
    {
      fallback: mode === "edit" ? "Failed to save the source." : "Failed to publish the source.",
      onError: sourceWriteError,
      onSuccess: (saved) => router.push(sourceHref(saved.id)),
    },
  );

  const remove = useMutation(() => deleteStandaloneSource(initial!.id), {
    fallback: "Failed to delete the source",
    onError: sourceWriteError,
    onSuccess: () => router.push(profileHref(initial?.owner.username ?? "")),
  });

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (save.loading || remove.loading) return;
    setValidationError(null);
    remove.reset();

    const blocked = sourcesBlockWrite([draft]);
    if (blocked) {
      setValidationError(blocked);
      return;
    }

    if (draftUrls(draft).length === 0 && !holdsFile(draft)) {
      setLinkInvalid(true);
      setValidationError("Add at least one link or file.");
      return;
    }

    if (capturePositionInvalid(draft)) {
      setValidationError("Enter valid capture coordinates, or clear both fields.");
      return;
    }

    setLinkInvalid(false);
    if (
      mode === "edit" &&
      initial &&
      initial.movable_events.length > 0 &&
      changesContent(draft, initial)
    ) {
      setMoving({
        picked: initial.movable_events.map((event) => event.id),
        note: "",
        noteMissing: false,
      });
      return;
    }
    void save.run();
  };

  const saveAndMove = () => {
    if (!moving || moving.picked.length === 0) return;
    if (moving.note.trim() === "") {
      setMoving({ ...moving, noteMissing: true });
      return;
    }
    setMoving(null);
    void save.run({ ids: moving.picked, note: moving.note });
  };

  const busy = save.loading || remove.loading;
  const saveAction = usePublishAction({ check: () => true, write: () => {} });

  const stickyActions =
    mode === "edit" && initial ? (
      <PublishActions
        disabled={busy}
        beforeButtons={
          <Link href={sourceHref(initial.id)} className={buttonClasses("ghost")}>
            <ActionIcon action="cancel" />
            Cancel
          </Link>
        }
        buttons={[
          {
            action: saveAction,
            label: "Save",
            busyLabel: SAVING_LABEL,
            busy: save.loading,
            variant: "primary",
            icon: "save",
            form: formId,
          },
        ]}
        trailing={
          <ConfirmButton
            icon
            label="Delete this source"
            disabled={busy || !initial.can_delete}
            title={
              !initial.can_delete
                ? "Remove this source from its events before deleting it."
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
      <Button
        action="send"
        type="submit"
        form={formId}
        variant="primary"
        disabled={save.loading}
        className="whitespace-nowrap"
      >
        {save.loading ? "Publishing…" : "Publish source"}
      </Button>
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
        <form id={formId} onSubmit={handleSubmit} noValidate className="space-y-4">
          {writeError && <ErrorNotice error={writeError} />}
          {validationError && <FieldError alert>{validationError}</FieldError>}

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
                    Check before publishing. Saving is not blocked.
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
        {moving && initial && (
          <Dialog
            title={`This change creates version ${initial.next_version_no}`}
            onClose={() => setMoving(null)}
            showClose={false}
            className="space-y-4"
          >
            <p className="text-neutral-300">Your published events that cite an earlier version:</p>
            <div className="divide-y divide-neutral-800">
              {initial.movable_events.map((event) => (
                <ToggleRow
                  key={event.id}
                  variant="setting"
                  label={event.title}
                  description={movableDescription(event)}
                  on={moving.picked.includes(event.id)}
                  onToggle={() =>
                    setMoving({
                      ...moving,
                      picked: moving.picked.includes(event.id)
                        ? moving.picked.filter((id) => id !== event.id)
                        : [...moving.picked, event.id],
                    })
                  }
                  className="py-2"
                />
              ))}
            </div>
            <VersionNotePanel
              note={moving.note}
              setNote={(note) => setMoving({ ...moving, note, noteMissing: false })}
              onSave={saveAndMove}
            />
            {moving.noteMissing && <FieldError alert>Add a version note.</FieldError>}
            <div className="flex flex-wrap justify-end gap-2">
              <Button action="cancel" variant="ghost" onClick={() => setMoving(null)}>
                Cancel
              </Button>
              <Button
                action="save"
                variant="secondary"
                onClick={() => {
                  setMoving(null);
                  void save.run();
                }}
              >
                Save without moving
              </Button>
              <Button
                action="save"
                variant="primary"
                disabled={moving.picked.length === 0}
                onClick={saveAndMove}
              >
                Save and move {countLabel(moving.picked.length, "event")}
              </Button>
            </div>
          </Dialog>
        )}
      </PageShell>
    </>
  );
}
