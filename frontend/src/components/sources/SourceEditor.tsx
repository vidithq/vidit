"use client";

import { useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { Download } from "lucide-react";

import { CoordinateInputs } from "@/components/records/CoordinateInputs";
import { LockedHint } from "@/components/records/LockedHint";
import { MediaManager } from "@/components/records/MediaManager";
import { TagsField } from "@/components/records/TagsField";
import {
  ArchiveBox,
  ArchiveSnapshotField,
  linkDescription,
} from "@/components/sources/ArchivedCopies";
import { Button } from "@/components/ui/Button";
import { DateTimeInput } from "@/components/ui/DateTimeInput";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { GifSplit } from "@/components/ui/GifSplit";
import { Card } from "@/components/ui/Card";
import { LEAD_BESIDE_SPLIT } from "@/components/ui/DetailRow";
import { FORM_INVALID_FIELD } from "@/components/ui/form-styles";
import { Input, Select } from "@/components/ui/Input";
import { LinkListInput } from "@/components/sources/LinkListInput";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { Switch } from "@/components/ui/Switch";
import { cn } from "@/lib/cn";
import { safeHostname } from "@/lib/format";
import {
  blankLink,
  CAPTURE_DEVICE_OPTIONS,
  capturePositionInvalid,
  draftUrls,
  isImportableLink,
  MAX_LINKS_PER_SOURCE,
  ROLE_LABELS,
  SOURCE_FIELDS,
  SOURCE_ROLES,
  SOURCE_TITLE_MAX_LEN,
  sourceName,
  SOURCE_URL_MAX_LEN,
  type CaptureDevice,
  type LinkDraft,
  type LinkPost,
  type SourceDraft,
  type SourceRole,
} from "@/lib/sources";
import type { Media, Tag } from "@/types";

import { SourceHeader } from "./SourceBlock";
import { SourceClipsControl } from "./SourceClipsControl";
import { SourceImageryCheck } from "./SourceImageryCheck";
import { FieldError } from "@/components/ui/ErrorNotice";

const ROLE_OPTIONS = SOURCE_ROLES.map((value) => ({ value, label: ROLE_LABELS[value] }));

/** The role picker of a source in an event form, named after the source (`name`). */
export function SourceRoleSearch({
  name,
  role,
  onChange,
}: {
  name: string;
  role: SourceRole | null;
  onChange: (role: SourceRole) => void;
}) {
  return (
    <OptionSearch
      single
      aria-label={`${name} role`}
      placeholder="Search roles"
      options={ROLE_OPTIONS}
      selected={role ? [role] : []}
      onChange={(next) => {
        if (next[0]) onChange(next[0] as SourceRole);
      }}
    />
  );
}

/** Which of the editor's fields a publish attempt flagged. */
export interface SourceEditorInvalid {
  link?: boolean;
  role?: boolean;
  captured?: boolean;
}

/** Whether a field under **Capture details** holds a value. */
function holdsDetails(draft: SourceDraft): boolean {
  const position = draft.captureLat.trim() !== "" || draft.captureLng.trim() !== "";
  return (
    draft.capturedDate !== "" ||
    draft.capturedTime !== "" ||
    position ||
    draft.tagIds.length > 0 ||
    draft.isGraphic
  );
}

function isBlankLink(link: LinkDraft): boolean {
  return (
    link.url.trim() === "" &&
    link.postedDate === "" &&
    link.postedTime === "" &&
    link.snapshotUrl.trim() === "" &&
    link.stored === null
  );
}

/**
 * One source block of an event form: the header (title and `actions`), the file (uploaded on its
 * own request as soon as it is picked), a row holding Role and Capture device side by side on
 * `@sm` and wider containers, then the links with their post time and archived copy (and the
 * imagery provider check on a satellite or aircraft source). **Capture details** holds the capture
 * time, capture position, tags and graphic flag.
 *
 * The editor holds no draft state of its own: `update` patches the draft in the form's list,
 * `onPickFile` hands a picked file to the list, which uploads it, `onImportLink` hands it a
 * link whose post's file it imports, and `onCopyProofImage` one of `proofImages`, the stored proof
 * images the slot may take a copy of while it is empty. `actions` is the header's slot for the
 * list's controls (remove).
 *
 * `variant="source"` omits Role and places Capture device alone between the file and links.
 * `variant="site-source"` is a site's satellite source: its capture device and role are fixed
 * (satellite, context), so neither shows, the capture time is required beside the file once the
 * card is at least 42rem wide, and `extra` (the source's note) closes the card in place of
 * **Capture details**.
 */
export function SourceEditor({
  draft,
  index,
  update,
  onPickFile,
  onImportLink,
  proofImages = [],
  onCopyProofImage,
  tags,
  setTags,
  suggestedTags,
  invalid = {},
  actions,
  variant = "event",
  name = sourceName(index),
  hideTitleField = false,
  extra,
}: {
  draft: SourceDraft;
  /** Position in the list, for the names ("Source 2"). */
  index: number;
  update: (patch: Partial<SourceDraft>) => void;
  onPickFile: (file: File) => void;
  onImportLink: (post: LinkPost) => void;
  /** The URLs of the proof images the slot offers, in proof order; empty offers none. */
  proofImages?: string[];
  onCopyProofImage?: (url: string) => void;
  /** The tag catalogue the event's Details card also reads; an event source only. */
  tags?: Tag[];
  setTags?: Dispatch<SetStateAction<Tag[]>>;
  suggestedTags?: Tag[];
  invalid?: SourceEditorInvalid;
  actions?: ReactNode;
  variant?: "event" | "site-source" | "source";
  /** The card's accessible name, placeholder fallback, and root of its fields' accessible names. */
  name?: string;
  /** Omits the header title input (e.g. when `PageShell`'s `titleField` edits the title). */
  hideTitleField?: boolean;
  /** What a site source adds after its links: the note. */
  extra?: ReactNode;
}) {
  const siteSource = variant === "site-source";
  const isSource = variant === "source";
  const id = (field: string) => `${draft.key}-${field}`;
  const file = draft.file;
  const hasFile = file !== null && file.state !== "failed";
  const positionInvalid = capturePositionInvalid(draft);
  // Opens on a source that already says more than the essentials; the analyst closes it.
  const [detailsOpen, setDetailsOpen] = useState(() => holdsDetails(draft));

  // A picked file previews from its object URL until the staged copy answers.
  const pending = file?.state === "uploading" ? file.file : null;
  // A staged upload is a source file, so it has derivatives like a stored one.
  const shown: Media | null =
    file?.state === "stored"
      ? file.media
      : file?.state === "staged"
        ? { ...file.upload, role: "source" }
        : null;

  const post = file?.state === "importing" || file?.state === "staged" ? file.post : undefined;
  const copied = file?.state === "copying" || file?.state === "staged" ? file.proof : undefined;
  const copiedIndex = copied === undefined ? -1 : proofImages.indexOf(copied);
  const proofLabel = (i: number) => `Proof image ${i + 1} of ${proofImages.length}`;

  const describe = (i: number, url: string) =>
    linkDescription(siteSource ? name.toLowerCase() : index, safeHostname(url.trim()), i, draft.links.length);

  const fileSlot = (
    <div className="space-y-1.5">
      <FieldLabel {...SOURCE_FIELDS.file} />
      {file?.state === "uploading" && file.frames ? (
        <GifSplit name={file.file.name} frames={file.frames} />
      ) : (
        <MediaManager
          file={shown ?? pending}
          onRemove={() => update({ file: null, clips: null })}
          onAdd={hasFile ? undefined : onPickFile}
          isGraphic={draft.graphicLocked}
        />
      )}
      {file?.state === "uploading" && !file.frames && (
        <p className="text-xs text-neutral-500" role="status">
          Uploading {file.file.name}…
        </p>
      )}
      {file?.state === "staged" && file.split && (
        <GifSplit key={file.upload.id} done name={file.split.name} frames={file.split.frames} />
      )}
      {!hasFile && proofImages.length > 0 && (
        <Button
          action="useProof"
          variant="ghost"
          onClick={() => onCopyProofImage?.(proofImages[0])}
          aria-label={`Use a proof image as the file of ${name.toLowerCase()}`}
        >
          Use a proof image
        </Button>
      )}
      {file?.state === "copying" && (
        <p className="text-xs text-neutral-500" role="status">
          Copying {copiedIndex >= 0 ? proofLabel(copiedIndex).toLowerCase() : "the proof image"}…
        </p>
      )}
      {copiedIndex >= 0 && proofImages.length > 1 && (
        <Select
          aria-label={`${name} proof image`}
          value={copiedIndex}
          disabled={file?.state === "copying"}
          onChange={(e) => onCopyProofImage?.(proofImages[Number(e.target.value)])}
        >
          {proofImages.map((url, i) => (
            <option key={url} value={i}>
              {proofLabel(i)}
            </option>
          ))}
        </Select>
      )}
      {file?.state === "importing" && (
        <p className="text-xs text-neutral-500" role="status">
          Importing the file from {safeHostname(file.post.url)}…
        </p>
      )}
      {post && post.kinds.length > 1 && (
        <Select
          aria-label={`${name} file from the post`}
          value={post.index}
          disabled={file?.state === "importing"}
          onChange={(e) => onImportLink({ ...post, index: Number(e.target.value) })}
        >
          {post.kinds.map((kind, i) => (
            <option key={i} value={i}>
              File {i + 1} of {post.kinds.length} ({kind === "image" ? "photo" : kind})
            </option>
          ))}
        </Select>
      )}
      {file?.state === "failed" && (
        <FieldError alert>
          {file.name}: {file.error}
        </FieldError>
      )}
      {variant === "event" &&
        (shown?.kind === "video" || (draft.clips && draft.clips.length > 0)) && (
          <div className="space-y-1.5 pt-1">
            <FieldLabel {...SOURCE_FIELDS.clips} />
            <SourceClipsControl
              clips={draft.clips}
              videoSrc={shown?.kind === "video" ? shown.storage_url : null}
              onChange={(clips) => update({ clips })}
            />
          </div>
        )}
    </div>
  );

  // Required on a site source, where the zone rule reads it; optional under Capture details otherwise.
  const captured = (
    <div className="grid grid-cols-1 gap-4 @sm:grid-cols-2">
      <div className="space-y-1.5">
        <FieldLabel
          {...SOURCE_FIELDS.captured_at}
          concept={siteSource ? "site_source_captured" : SOURCE_FIELDS.captured_at.concept}
          htmlFor={id("captured_at")}
          invalid={invalid.captured}
        />
        <DateTimeInput
          id={id("captured_at")}
          type="date"
          value={draft.capturedDate}
          required={siteSource}
          invalid={invalid.captured}
          onChange={(e) => {
            const capturedDate = e.target.value;
            update({
              capturedDate,
              ...(capturedDate === "" ? { capturedTime: "" } : {}),
            });
          }}
        />
      </div>
      <div className="space-y-1.5">
        <FieldLabel label="Time (UTC)" htmlFor={id("captured_time")} />
        <DateTimeInput
          id={id("captured_time")}
          type="time"
          value={draft.capturedTime}
          disabled={draft.capturedDate === ""}
          onChange={(e) => update({ capturedTime: e.target.value })}
        />
      </div>
    </div>
  );

  const roleField = (
    <div className={invalid.role ? `space-y-1.5 ${FORM_INVALID_FIELD}` : "space-y-1.5"}>
      <FieldLabel {...SOURCE_FIELDS.role} />
      <SourceRoleSearch name={name} role={draft.role} onChange={(role) => update({ role })} />
    </div>
  );

  const captureDeviceField = (
    <div className="space-y-1.5">
      <FieldLabel {...SOURCE_FIELDS.capture_device} htmlFor={id("capture_device")} />
      <OptionSearch
        single
        clearable
        id={id("capture_device")}
        aria-label={`${name} capture device`}
        placeholder="Search capture devices"
        options={CAPTURE_DEVICE_OPTIONS}
        selected={draft.captureDevice ? [draft.captureDevice] : []}
        onChange={(next) =>
          update({ captureDevice: (next[0] ?? null) as CaptureDevice | null })
        }
      />
    </div>
  );

  const essentials = siteSource ? (
    <div className="space-y-4">{captured}</div>
  ) : isSource ? (
    captureDeviceField
  ) : (
    <div className="grid grid-cols-1 gap-4 @sm:grid-cols-2">
      {roleField}
      {captureDeviceField}
    </div>
  );

  const details = (
    <div className="space-y-4">
      <SectionEyebrow
        as="h3"
        margin="none"
        title="Capture details"
        toggle={{
          open: detailsOpen,
          onToggle: () => setDetailsOpen((open) => !open),
          controls: id("details"),
        }}
      />
      {/* Hidden rather than unmounted, so a field inside keeps what it holds. */}
      <div id={id("details")} hidden={!detailsOpen} className="space-y-4">
        {captured}

        <div className="space-y-1.5">
          <FieldLabel {...SOURCE_FIELDS.capture_position} />
          <CoordinateInputs
            idPrefix={id("capture_")}
            required={false}
            lat={draft.captureLat}
            setLat={(captureLat) => update({ captureLat })}
            lng={draft.captureLng}
            setLng={(captureLng) => update({ captureLng })}
            invalid={positionInvalid}
          />
        </div>

        {tags && setTags && (
          <TagsField
            tags={tags}
            setTags={setTags}
            suggested={suggestedTags}
            selected={draft.tagIds}
            setSelected={(tagIds) => update({ tagIds })}
            owner={name}
          />
        )}

        {/* A `span` label plus the switch's own name: not a labelable field. */}
        <div className="flex items-center justify-between gap-4">
          <FieldLabel
            {...SOURCE_FIELDS.is_graphic}
            trailing={draft.graphicLocked && <LockedHint>admin only to unset</LockedHint>}
          />
          <Switch
            on={draft.isGraphic}
            onToggle={() => update({ isGraphic: !draft.isGraphic })}
            disabled={draft.graphicLocked}
            aria-label={`${name} graphic content`}
          />
        </div>
      </div>
    </div>
  );

  const rest = (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <div className={invalid.link && draft.links.length === 0 ? FORM_INVALID_FIELD : undefined}>
          <LinkListInput<LinkDraft>
            rows={draft.links}
            onChange={(links) => update({ links })}
            urlOf={(link) => link.url}
            withUrl={(link, url) => ({ ...link, url })}
            blank={blankLink}
            max={MAX_LINKS_PER_SOURCE}
            maxLength={SOURCE_URL_MAX_LEN}
            itemLabel={`${name} link`}
            addText="Add a link"
            addName={`Add a link to ${name.toLowerCase()}`}
            placeholder={
              siteSource ? "https://browser.dataspace.copernicus.eu/?…" : "https://t.me/channel/12345"
            }
            invalid={invalid.link}
            heading={
              <FieldLabel
                {...SOURCE_FIELDS.links}
                label={`${SOURCE_FIELDS.links.label} (${draftUrls(draft).length})`}
                invalid={invalid.link}
              />
            }
            isRowBlank={isBlankLink}
            columns={[
              {
                header: "Posted date",
                width: "9.5rem",
                cell: ({ index: i, row, update: updateLink }) => (
                  <DateTimeInput
                    type="date"
                    variant="compact"
                    aria-label={`Posted date, ${describe(i, row.url)}`}
                    title="Date the file was posted at this link (UTC)"
                    value={row.postedDate}
                    onChange={(e) => {
                      const postedDate = e.target.value;
                      updateLink({
                        ...row,
                        postedDate,
                        ...(postedDate === "" ? { postedTime: "" } : {}),
                      });
                    }}
                  />
                ),
              },
              {
                header: "Time (UTC)",
                width: "6.5rem",
                cell: ({ index: i, row, update: updateLink }) => (
                  <DateTimeInput
                    type="time"
                    variant="compact"
                    aria-label={`Posted time (UTC), ${describe(i, row.url)}`}
                    title="Time the file was posted at this link (UTC, optional)"
                    value={row.postedTime}
                    disabled={row.postedDate === ""}
                    onChange={(e) => updateLink({ ...row, postedTime: e.target.value })}
                  />
                ),
              },
              {
                header: "Archive",
                width: "auto",
                cell: ({ index: i, row, expanded, toggle }) => (
                  <ArchiveBox
                    describes={describe(i, row.url)}
                    snapshot={row.snapshotUrl}
                    expanded={expanded}
                    onToggle={toggle}
                  />
                ),
              },
              ...(hasFile || !draft.links.some((link) => isImportableLink(link.url))
                ? []
                : [
                    {
                      header: "Import",
                      width: "auto",
                      cell: ({ index: i, row }: { index: number; row: LinkDraft }) =>
                        isImportableLink(row.url) && (
                          <Button
                            icon
                            variant="ghost"
                            onClick={() => onImportLink({ url: row.url.trim(), index: 0, kinds: [] })}
                            aria-label={`Import the file of ${describe(i, row.url)}`}
                            title="Import file from link"
                          >
                            <Download size={14} />
                          </Button>
                        ),
                    },
                  ]),
            ]}
            expansion={({ index: i, row, update: updateLink }) => (
              <ArchiveSnapshotField
                link={row.url}
                describes={describe(i, row.url)}
                value={row.snapshotUrl}
                onChange={(snapshotUrl) => updateLink({ ...row, snapshotUrl })}
              />
            )}
          />
        </div>
        <SourceImageryCheck draft={draft} />
      </div>

      {siteSource ? extra : details}
    </div>
  );

  const titleInput = !hideTitleField ? (
    <Input
      id={id("title")}
      // Named apart from the event's Title field and the other editors' titles.
      aria-label={`${name} title`}
      value={draft.title}
      maxLength={SOURCE_TITLE_MAX_LEN}
      onChange={(e) => update({ title: e.target.value })}
      placeholder={name}
      className="font-medium"
    />
  ) : undefined;

  const headerActions =
    draft.duplicatedFromUsername || actions ? (
      <>
        {draft.duplicatedFromUsername && (
          <Pill tone="neutral">
            Duplicate of {draft.duplicatedFromUsername}&apos;s source, media reused
          </Pill>
        )}
        {actions}
      </>
    ) : undefined;

  return (
    <Card as="section" aria-label={name} dense className="@container">
      {(titleInput || headerActions) && (
        <SourceHeader titleField={titleInput} actions={headerActions} />
      )}
      {/* A site source sets the file left of the required capture time (3:2, `DetailCard
          leadBeside`) once the card is 42rem wide, with links and note spanning both columns
          below; event and standalone source pages stack the file, the top fields row, and the rest
          across the card width. */}
      <div className={cn("grid gap-4", siteSource && cn(LEAD_BESIDE_SPLIT, "@2xl:gap-x-5"))}>
        {fileSlot}
        {essentials}
        <div className={cn(siteSource && "@2xl:col-span-2")}>{rest}</div>
      </div>
    </Card>
  );
}
