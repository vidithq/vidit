"use client";

import { useEffect, useMemo, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import Link from "next/link";
import { Lock, MoveLeft, MoveRight } from "lucide-react";

import { SourceBlock } from "@/components/sources/SourceBlock";
import {
  SourceEditor,
  SourceRoleSearch,
  type SourceEditorInvalid,
} from "@/components/sources/SourceEditor";
import { SourcePickerPopover } from "@/components/sources/SourcePickerPopover";
import { SourceProbeMatches, useSourceProbe } from "@/components/sources/SourceProbeMatches";
import { SourcesRow } from "@/components/sources/SourcesRow";
import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { TEXT_LINK } from "@/components/ui/styles";
import type { HorizontalScrollerHandle } from "@/components/ui/HorizontalScroller";
import { isSnapshotUrl, SNAPSHOT_HINT } from "@/components/sources/ArchivedCopies";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import type { MissingFieldKey } from "@/lib/eventMeta";
import {
  citedMatchDraft,
  currentVersionDraft,
  draftUrls,
  duplicatedDraft,
  duplicateSource,
  fileRunning,
  getStandaloneSource,
  holdsFile,
  importSourceFile,
  isEvidenceRole,
  isForeignSource,
  MAX_SOURCES_PER_EVENT,
  newSourceDraft,
  proofImagesFor,
  readOnlySource,
  sourceDraftFromExisting,
  sourceName,
  stageProofImage,
  uploadError,
  uploadsRunning,
  uploadSourceFile,
  UPLOADS_RUNNING_MESSAGE,
  type LinkPost,
  type ProofImages,
  type Source,
  type SourceDraft,
  type SourceFile,
  type SourceMatch,
  type SourceRole,
  type StandaloneSourceDetail,
  type StandaloneSourceListItem,
  type Upload,
} from "@/lib/sources";
import { safeHostname } from "@/lib/format";
import { sourceHref } from "@/lib/routes";
import { gifSplitFrames } from "@/lib/proofImages";
import type { Tag } from "@/types";
import { FieldError } from "@/components/ui/ErrorNotice";

let uploadToken = 0;

/**
 * The **Sources** section every event form carries: the event page's `SourcesRow`, one
 * `SourceEditor` per source (a lone one `wide`, its file beside its fields), **Add a source** in
 * its header (capped at `MAX_SOURCES_PER_EVENT`), and per editor a move earlier, a move later and
 * a two-click remove. The list order is the order the write posts and readers see. Every editor
 * stays mounted, so one scrolled out of view keeps its upload.
 *
 * A picked file uploads at once, on its own request; the editor keeps the staged upload, and the
 * event write names it. A GIF stages one file per frame: the first fills the editor that picked
 * it, and each further frame opens a source after it; the slot names the split while it runs. A file imported from a link stages the same
 * way, through the link's post. On a form that edits a stored event, an empty direct or indirect
 * editor can take a copy of one of its `proofImages` while no such source holds a file. A file
 * picked, imported, copied or removed while an upload runs drops that upload's answer.
 *
 * Only the owner of a source edits it: a source another analyst owns, like a source the event
 * cites an earlier version of, shows read-only (`ReadOnlySource`), with its role and place still
 * the form's to set.
 */
export function SourcesField({
  sources,
  setSources,
  tags,
  setTags,
  suggestedTags,
  invalidKeys,
  attempt = 0,
  proofImages,
  currentUsername,
}: {
  sources: SourceDraft[];
  setSources: Dispatch<SetStateAction<SourceDraft[]>>;
  tags: Tag[];
  setTags: Dispatch<SetStateAction<Tag[]>>;
  suggestedTags?: Tag[];
  /** The keys a publish attempt flagged (`useIncompleteForm`). */
  invalidKeys: ReadonlySet<MissingFieldKey>;
  /** `useIncompleteForm`'s attempt count: each new one shows the first source with a gap. */
  attempt?: number;
  /** The stored proof images of the edited event, which an empty slot can take a copy of. */
  proofImages?: ProofImages;
  /** Signed-in analyst username, to tell an own source from another analyst's. */
  currentUsername?: string | null;
}) {
  const auth = useOptionalAuth();
  const resolvedUsername = currentUsername !== undefined ? currentUsername : (auth?.user?.username ?? null);
  const atCap = sources.length >= MAX_SOURCES_PER_EVENT;

  const { update, pickFile, importLink, copyProofImage } = sourceDraftUpdaters(setSources);

  const scroller = useRef<HorizontalScrollerHandle>(null);
  // A source to show once the list renders: the one Add a source appended, the neighbour of a
  // removed one. A publish attempt that flags a source shows the first one with a gap instead.
  const reveal = useRef<string | null>(null);
  const handledAttempt = useRef(attempt);
  useEffect(() => {
    let key = reveal.current;
    reveal.current = null;
    if (handledAttempt.current !== attempt) {
      handledAttempt.current = attempt;
      key = firstGap(sources, invalidKeys) ?? key;
    }
    const index = key === null ? -1 : sources.findIndex((d) => d.key === key);
    if (index >= 0) scroller.current?.show(index);
  }, [sources, attempt, invalidKeys]);

  const add = () => {
    const draft = newSourceDraft();
    reveal.current = draft.key;
    setSources((prev) => [...prev, draft]);
  };

  const isBlankPlaceholder = (draft: SourceDraft) =>
    !draft.id &&
    !draft.sourceId &&
    draft.title.trim() === "" &&
    draft.captureDevice === null &&
    draft.capturedDate === "" &&
    draft.capturedTime === "" &&
    draft.captureLat.trim() === "" &&
    draft.captureLng.trim() === "" &&
    draft.tagIds.length === 0 &&
    !draft.isGraphic &&
    draft.file === null &&
    draftUrls(draft).length === 0;

  const attachExisting = (source: StandaloneSourceListItem) => {
    const attached = sourceDraftFromExisting(source, "direct", resolvedUsername);
    reveal.current = attached.key;
    setSources((prev) => {
      if (prev.length === 1 && isBlankPlaceholder(prev[0])) {
        return [attached];
      }
      if (prev.length >= MAX_SOURCES_PER_EVENT) return prev;
      return [...prev, attached];
    });
  };

  const attachedIds = sources.flatMap((d) =>
    [d.id, d.sourceId, d.duplicatedFromSourceId, d.replacesDraftSourceId].filter(
      (v): v is string => Boolean(v),
    ),
  );

  const remove = (index: number) => {
    reveal.current = (sources[index + 1] ?? sources[index - 1])?.key ?? null;
    setSources((prev) => prev.filter((d) => d.key !== sources[index].key));
  };

  // The control that moved a source keeps the focus, or hands it to its pair at the row's end.
  const moved = useRef<{ key: string; step: Step } | null>(null);
  const move = (index: number, step: Step) => {
    const key = sources[index].key;
    reveal.current = key;
    moved.current = { key, step };
    setSources((prev) => moveDraft(prev, key, step));
  };
  useEffect(() => {
    const focus = moved.current;
    moved.current = null;
    if (!focus) return;
    const control = (step: Step) =>
      document.querySelector<HTMLButtonElement>(
        `[data-source-move="${focus.key}"][data-step="${step}"]`
      );
    const same = control(focus.step);
    (same && !same.disabled ? same : control(-focus.step as Step))?.focus();
  }, [sources]);

  const fileMissing = invalidKeys.has("source_file");
  const roleMissing = invalidKeys.has("source_role");

  return (
    <SourcesRow
      ref={scroller}
      count={sources.length}
      invalid={fileMissing || roleMissing}
      note={
        (fileMissing && <FieldError>Add a file to a direct or indirect source.</FieldError>) ||
        (roleMissing && <FieldError>Set a source role to direct or indirect.</FieldError>)
      }
      actions={
        <>
          {atCap && (
            <span className="text-xs text-neutral-500">{MAX_SOURCES_PER_EVENT} maximum.</span>
          )}
          <SourcePickerPopover
            disabled={atCap}
            attachedIds={attachedIds}
            onSelect={attachExisting}
          />
          <Button action="add" variant="ghost" disabled={atCap} onClick={add}>
            Add a source
          </Button>
        </>
      }
    >
      {sources.map((draft, index) => {
        const actions = sources.length > 1 && (
          <>
            <MoveSource
              draftKey={draft.key}
              index={index}
              step={-1}
              disabled={index === 0}
              onMove={() => move(index, -1)}
            />
            <MoveSource
              draftKey={draft.key}
              index={index}
              step={1}
              disabled={index === sources.length - 1}
              onMove={() => move(index, 1)}
            />
            <RemoveSource index={index} onRemove={() => remove(index)} />
          </>
        );
        const swap = (next: (d: SourceDraft) => SourceDraft) =>
          setSources((prev) => prev.map((d) => (d.key === draft.key ? next(d) : d)));
        const readOnly = readOnlySource(draft, resolvedUsername);
        if (readOnly) {
          return (
            <ReadOnlySource
              key={draft.key}
              source={readOnly}
              role={draft.role}
              foreign={isForeignSource(readOnly, resolvedUsername)}
              index={index}
              actions={actions}
              wide={sources.length === 1}
              onRole={(role) => update(draft.key)({ role })}
              onCurrent={(current) => swap((d) => currentVersionDraft(d, current, resolvedUsername))}
              onDuplicate={(duplicate) => swap((d) => duplicatedDraft(d, duplicate))}
            />
          );
        }
        return (
          <EditableSourceCard
            key={draft.key}
            draft={draft}
            index={index}
            attachedIds={attachedIds}
            currentUsername={resolvedUsername}
            update={update(draft.key)}
            onPickFile={(file) => void pickFile(draft.key)(file)}
            onImportLink={(post) => void importLink(draft.key)(post)}
            proofImages={proofImagesFor(draft, sources, proofImages)}
            onCopyProofImage={(url) =>
              proofImages && void copyProofImage(draft.key, proofImages.eventId)(url)
            }
            onCite={(detail) => swap((d) => citedMatchDraft(d, detail, resolvedUsername))}
            tags={tags}
            setTags={setTags}
            suggestedTags={suggestedTags}
            invalid={sourceGaps(draft, invalidKeys)}
            actions={actions}
            wide={sources.length === 1}
          />
        );
      })}
    </SourcesRow>
  );
}

/**
 * The writers a form's source editors take: `update(key)` patches one draft, `pickFile(key)`
 * uploads a picked file at once, on its own request, `importLink(key)` stages the file of a
 * link's post the same way, and `copyProofImage(key, eventId)` a copy of a stored proof image. The answer lands on the draft only while that same request is still
 * its file, so a file picked, imported or removed while a request runs drops the answer. The
 * frames of a GIF past the first land as new drafts (`placeUploads`), within `maxSources`.
 */
export function sourceDraftUpdaters(
  setSources: Dispatch<SetStateAction<SourceDraft[]>>,
  maxSources = MAX_SOURCES_PER_EVENT
) {
  const update = (key: string) => (patch: Partial<SourceDraft>) =>
    setSources((prev) => prev.map((d) => (d.key === key ? { ...d, ...patch } : d)));

  const settle = (key: string, token: number, file: SourceFile) =>
    setSources((prev) =>
      prev.map((d) =>
        d.key === key && fileRunning(d.file) && d.file.token === token
          ? { ...d, file }
          : d
      )
    );

  const pickFile = (key: string) => async (file: File) => {
    const token = ++uploadToken;
    update(key)({ file: { state: "uploading", file, token } });
    void gifSplitFrames(file).then(
      (frames) => frames !== null && settle(key, token, { state: "uploading", file, token, frames })
    );
    let uploads: Upload[];
    try {
      uploads = await uploadSourceFile(file);
    } catch (err) {
      settle(key, token, { state: "failed", name: file.name, error: uploadError(err) });
      return;
    }
    setSources((prev) => placeUploads(prev, key, token, uploads, file.name, maxSources));
  };

  const importLink = (key: string) => async (post: LinkPost) => {
    const token = ++uploadToken;
    update(key)({ file: { state: "importing", post, token } });
    try {
      const { post_media: kinds, ...upload } = await importSourceFile(post.url, post.index);
      settle(key, token, { state: "staged", upload, post: { ...post, kinds } });
    } catch (err) {
      settle(key, token, { state: "failed", name: safeHostname(post.url), error: uploadError(err) });
    }
  };

  const copyProofImage = (key: string, eventId: string) => async (url: string) => {
    const token = ++uploadToken;
    update(key)({ file: { state: "copying", proof: url, token } });
    try {
      const upload = await stageProofImage(eventId, url);
      settle(key, token, { state: "staged", upload, proof: url });
    } catch (err) {
      settle(key, token, { state: "failed", name: "Proof image", error: uploadError(err) });
    }
  };

  return { update, pickFile, importLink, copyProofImage };
}

/** The drafts once a pick's staged files land: the first fills the draft that picked it, and each
 *  further frame of a GIF a new draft after it, with the same level and kind. When the frames would
 *  pass `maxSources`, the picking draft fails with why instead. */
function placeUploads(
  drafts: SourceDraft[],
  key: string,
  token: number,
  uploads: Upload[],
  name: string,
  maxSources: number
): SourceDraft[] {
  const index = drafts.findIndex(
    (d) => d.key === key && fileRunning(d.file) && d.file.token === token
  );
  if (index < 0) return drafts;
  const picked = drafts[index];
  const [first, ...rest] = uploads;
  const room = maxSources - drafts.length + 1;
  if (rest.length >= room) {
    const error = `This GIF holds ${uploads.length} frames, one file each, and the form has room for ${room}.`;
    return drafts.map((d, i) => (i === index ? { ...d, file: { state: "failed", name, error } } : d));
  }
  const added = rest.map(
    (upload): SourceDraft => ({
      ...newSourceDraft(),
      role: picked.role,
      captureDevice: picked.captureDevice,
      file: { state: "staged", upload },
    })
  );
  const split = rest.length > 0 ? { name, frames: uploads.length } : undefined;
  return [
    ...drafts.slice(0, index),
    { ...picked, file: { state: "staged", upload: first, split } },
    ...added,
    ...drafts.slice(index + 1),
  ];
}

type Step = -1 | 1;

/** The drafts with the one under `key` swapped with its neighbour `step` away; the same list at
 *  either end. */
function moveDraft(drafts: SourceDraft[], key: string, step: Step): SourceDraft[] {
  const from = drafts.findIndex((d) => d.key === key);
  const to = from + step;
  if (from < 0 || to < 0 || to >= drafts.length) return drafts;
  const next = [...drafts];
  [next[from], next[to]] = [next[to], next[from]];
  return next;
}

/** One editable source card in an event form, with live public-source probing and one-click
 *  citation swap. */
function EditableSourceCard({
  draft,
  index,
  attachedIds,
  currentUsername,
  update,
  onPickFile,
  onImportLink,
  proofImages,
  onCopyProofImage,
  onCite,
  tags,
  setTags,
  suggestedTags,
  invalid,
  actions,
  wide,
}: {
  draft: SourceDraft;
  index: number;
  attachedIds: string[];
  currentUsername: string | null;
  update: (patch: Partial<SourceDraft>) => void;
  onPickFile: (file: File) => void;
  onImportLink: (post: LinkPost) => void;
  proofImages: string[];
  onCopyProofImage: (url: string) => void;
  onCite: (detail: StandaloneSourceDetail) => void;
  tags: Tag[];
  setTags: Dispatch<SetStateAction<Tag[]>>;
  suggestedTags?: Tag[];
  invalid: SourceEditorInvalid;
  actions: ReactNode;
  wide: boolean;
}) {
  const excludeIds = useMemo(() => new Set(attachedIds), [attachedIds]);
  const matches = useSourceProbe({ enabled: true, draft, excludeIds });
  const [citingId, setCitingId] = useState<string | null>(null);
  const cite = useMutation(
    (match: SourceMatch) => {
      setCitingId(match.id);
      return getStandaloneSource(match.id);
    },
    {
      fallback: "Failed to load the source.",
      onSuccess: (detail) => {
        setCitingId(null);
        onCite(detail);
      },
      onError: () => {
        setCitingId(null);
        return undefined;
      },
    },
  );

  const banner =
    matches.length > 0 ? (
      <SourceProbeMatches
        matches={matches}
        currentUsername={currentUsername}
        onCite={(match) => void cite.run(match)}
        citingId={cite.loading ? citingId : null}
        citeError={cite.error}
      />
    ) : undefined;

  return (
    <SourceEditor
      draft={draft}
      index={index}
      update={update}
      onPickFile={onPickFile}
      onImportLink={onImportLink}
      proofImages={proofImages}
      onCopyProofImage={onCopyProofImage}
      tags={tags}
      setTags={setTags}
      suggestedTags={suggestedTags}
      invalid={invalid}
      actions={actions}
      wide={wide}
      banner={banner}
    />
  );
}

/** An editor's move control: a ghost icon button that swaps the source with its neighbour. */
function MoveSource({
  draftKey,
  index,
  step,
  disabled,
  onMove,
}: {
  draftKey: string;
  index: number;
  step: Step;
  disabled: boolean;
  onMove: () => void;
}) {
  const Icon = step === -1 ? MoveLeft : MoveRight;
  return (
    <Button
      icon
      variant="ghost"
      aria-label={`Move ${sourceName(index).toLowerCase()} ${step === -1 ? "earlier" : "later"}`}
      disabled={disabled}
      onClick={onMove}
      data-source-move={draftKey}
      data-step={step}
    >
      <Icon size={14} />
    </Button>
  );
}

/** A source the form cites as it stands, read-only: one the event cites an earlier version of,
 *  with the swap to the current version, and one another analyst owns, named, with the swap to
 *  the analyst's duplicate. Each swap loads its source and puts it in this place with the same
 *  role. The role stays the form's to set. */
function ReadOnlySource({
  source,
  role,
  foreign,
  index,
  actions,
  wide,
  onRole,
  onCurrent,
  onDuplicate,
}: {
  source: Source;
  role: SourceRole | null;
  foreign: boolean;
  index: number;
  actions: ReactNode;
  wide: boolean;
  onRole: (role: SourceRole) => void;
  onCurrent: (current: StandaloneSourceDetail) => void;
  onDuplicate: (duplicate: StandaloneSourceDetail) => void;
}) {
  const current = useMutation(() => getStandaloneSource(source.head_id ?? source.id), {
    fallback: "Failed to load the current version.",
    onSuccess: onCurrent,
  });
  const duplicate = useMutation(() => duplicateSource(source.id), {
    fallback: "Failed to duplicate the source.",
    onSuccess: onDuplicate,
  });
  const name = sourceName(index);
  const owner = source.owner?.username;
  const reason = !source.head_id
    ? owner
      ? `Owned by ${owner} (read-only)`
      : "Read-only source"
    : foreign
      ? owner
        ? `Version ${source.version_no} · Owned by ${owner}`
        : `Version ${source.version_no} (read-only)`
      : `Version ${source.version_no} (read-only)`;
  const subtitle = (
    <div className="space-y-1">
      <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-neutral-400">
        <Lock size={11} aria-hidden className="shrink-0 text-neutral-500" />
        <span>
          {reason}
          {source.head_id && (
            <>
              {" · "}
              <Link href={sourceHref(source.head_id)} target="_blank" className={TEXT_LINK}>
                View current version
              </Link>
            </>
          )}
        </span>
      </p>
      {current.error && <FieldError alert>{current.error}</FieldError>}
      {duplicate.error && <FieldError alert>{duplicate.error}</FieldError>}
    </div>
  );
  const cardActions = (
    <>
      {source.head_id && (
        <Button
          action="continue"
          variant="ghost"
          disabled={current.loading}
          onClick={() => void current.run()}
        >
          Use v{source.current_version_no}
        </Button>
      )}
      {foreign && (
        <Button
          icon
          action="duplicate"
          variant="ghost"
          aria-label="Duplicate to my sources"
          disabled={duplicate.loading}
          onClick={() => void duplicate.run()}
        />
      )}
      {actions}
    </>
  );
  return (
    <SourceBlock
      source={source}
      index={index}
      alt={name}
      wide={wide}
      hideExport
      linkToSource={false}
      subtitle={subtitle}
      actions={cardActions}
      roleControl={<SourceRoleSearch name={name} role={role} onChange={onRole} />}
    />
  );
}

/** An editor's red trash button, which confirms in place. */
function RemoveSource({ index, onRemove }: { index: number; onRemove: () => void }) {
  return (
    <ConfirmButton icon label={`Remove ${sourceName(index).toLowerCase()}`} onConfirm={onRemove} />
  );
}

/** The fields of one editor a publish attempt flagged. */
function sourceGaps(draft: SourceDraft, invalidKeys: ReadonlySet<MissingFieldKey>): SourceEditorInvalid {
  return {
    link: invalidKeys.has("source_link") && draftUrls(draft).length === 0 && !holdsFile(draft),
    role: invalidKeys.has("source_role") && holdsFile(draft),
  };
}

/** The first editor a publish attempt flagged: a source with neither a link nor a file, else the
 *  first direct or indirect source when none carries a file. */
function firstGap(drafts: SourceDraft[], invalidKeys: ReadonlySet<MissingFieldKey>): string | null {
  const gap =
    drafts.find((d) => sourceGaps(d, invalidKeys).link) ??
    (invalidKeys.has("source_file") ? drafts.find((d) => isEvidenceRole(d.role)) : undefined) ??
    (invalidKeys.has("source_role") ? drafts.find(holdsFile) : undefined);
  return gap?.key ?? null;
}

/** Whether a pasted archived copy cannot be one (`isSnapshotUrl`): the form refuses it before
 *  the write, with `SNAPSHOT_HINT`. A copy is optional, so a blank one passes. */
export function pastedSnapshotRefused(drafts: SourceDraft[]): boolean {
  return drafts.some((d) =>
    d.links.some((l) => l.snapshotUrl.trim() !== "" && !isSnapshotUrl(l.snapshotUrl))
  );
}

/** The check every event form runs before its write, past the floor: a running upload or a
 *  refused archived copy. Null when the write may go. */
export function sourcesBlockWrite(drafts: SourceDraft[]): string | null {
  if (uploadsRunning(drafts)) return UPLOADS_RUNNING_MESSAGE;
  if (pastedSnapshotRefused(drafts)) return SNAPSHOT_HINT;
  return null;
}
