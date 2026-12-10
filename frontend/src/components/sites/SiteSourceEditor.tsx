"use client";

import { useState, type ReactNode } from "react";

import { mismatchedArchiveSnapshots } from "@/components/sources/ArchivedCopies";
import { SourceEditor } from "@/components/sources/SourceEditor";
import { sourceDraftUpdaters, sourcesBlockWrite } from "@/components/sources/SourcesField";
import { PublishActions, type PublishAction } from "@/components/records/PublishActions";
import type { ButtonAction } from "@/components/ui/Button";
import { CharCounter } from "@/components/ui/CharCounter";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Textarea } from "@/components/ui/Input";
import type { ReadableError } from "@/lib/errors";
import {
  SITE_SOURCE_NOTE_MAX_LEN,
  newSiteSourceDraft,
  siteSourceMissing,
  siteSourcePayload,
  todayUtc,
} from "@/lib/sites";
import type { SourceDraft } from "@/lib/sources";

/** A site source form's state: the one source draft and the note. */
export function useSiteSourceDraft() {
  const [drafts, setDrafts] = useState<SourceDraft[]>(() => [newSiteSourceDraft()]);
  const [note, setNote] = useState("");
  const draft = drafts[0];
  return {
    drafts,
    setDrafts,
    note,
    setNote,
    /** What the source still lacks, as labels. */
    missing: siteSourceMissing(draft, note, todayUtc()),
    /** A running upload or a refused archived copy, which hold the write. */
    held: sourcesBlockWrite(drafts),
    /** Pasted snapshots that visibly archive another link, confirmed on submit. */
    mismatchedSnapshots: mismatchedArchiveSnapshots(drafts),
    payload: () => siteSourcePayload(draft, note),
  };
}

/**
 * The source of a site form: the event form's source editor in its site source shape (the file,
 * the title, the required capture time, the links with their archive and the imagery provider
 * check), closed by the note. `flagged` turns the fields a write attempt found missing red.
 */
export function SiteSourceEditor({
  state,
  flagged,
  name,
  actions,
}: {
  state: ReturnType<typeof useSiteSourceDraft>;
  flagged: boolean;
  /** The card's heading: *Source N*, numbered after the site's sources. */
  name: string;
  /** Controls in the card's header (an edit form's discard). */
  actions?: ReactNode;
}) {
  const { drafts, setDrafts, note, setNote } = state;
  const draft = drafts[0];
  const { update, pickFile, importLink } = sourceDraftUpdaters(setDrafts, 1);
  const noteTooLong = note.length > SITE_SOURCE_NOTE_MAX_LEN;
  return (
    <SourceEditor
      draft={draft}
      index={0}
      name={name}
      variant="site-source"
      wide
      actions={actions}
      update={update(draft.key)}
      onPickFile={(file) => void pickFile(draft.key)(file)}
      onImportLink={(post) => void importLink(draft.key)(post)}
      invalid={{
        captured: flagged && !draft.capturedDate,
        link: flagged && draft.links.every((l) => !l.url.trim()),
      }}
      extra={
        <div className="space-y-1.5">
          <FieldLabel
            label="Note"
            concept="site_source_note"
            htmlFor={`${draft.key}-note`}
            invalid={noteTooLong}
            trailing={<CharCounter length={note.length} max={SITE_SOURCE_NOTE_MAX_LEN} />}
          />
          <Textarea
            id={`${draft.key}-note`}
            rows={3}
            value={note}
            invalid={noteTooLong}
            onChange={(e) => setNote(e.target.value)}
            placeholder="For example Two new sheds south of the berm."
          />
        </div>
      }
    />
  );
}

/**
 * The pinned write of a site form, the event forms' `PublishActions` with one button, and the
 * hidden announcer under it.
 */
export function SiteWriteActions({
  action,
  label,
  busyLabel,
  icon,
  missing,
  busy,
  error,
  form,
}: {
  action: PublishAction;
  label: string;
  busyLabel: string;
  icon: ButtonAction;
  missing: string[];
  busy: boolean;
  error: ReadableError | string | null;
  form?: string;
}) {
  return (
    <div className="max-w-sm">
      <PublishActions
        disabled={busy}
        error={error}
        buttons={[
          {
            action,
            label,
            busyLabel,
            busy,
            variant: "primary",
            icon,
            form,
            missing: missing.map((m) => ({ label: m })),
          },
        ]}
      />
    </div>
  );
}
