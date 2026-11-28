"use client";

import { useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { Download } from "lucide-react";

import { CoordinateInputs } from "@/components/event-form/CoordinateInputs";
import { MediaManager } from "@/components/event-form/MediaManager";
import { LockedHint } from "@/components/event-form/fields/LockedHint";
import { OsaLicenseField } from "@/components/osa/OsaMetadata";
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
import { LinkListInput } from "@/components/ui/LinkListInput";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { Switch } from "@/components/ui/Switch";
import { TagsField } from "@/components/ui/TagPicker";
import { cn } from "@/lib/cn";
import { safeHostname } from "@/lib/format";
import {
  CAPTURE_DEVICE_LABELS,
  CAPTURE_DEVICES,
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
import { SourceImageryCheck } from "./SourceImageryCheck";
import { FieldError } from "@/components/ui/ErrorNotice";

const ROLE_OPTIONS = SOURCE_ROLES.map((value) => ({ value, label: ROLE_LABELS[value] }));
const CAPTURE_DEVICE_OPTIONS = CAPTURE_DEVICES.map((value) => ({
  value,
  label: CAPTURE_DEVICE_LABELS[value],
}));

/** Which of the editor's fields a publish attempt flagged. */
export interface SourceEditorInvalid {
  link?: boolean;
  captured?: boolean;
}

/** Whether a field under **Capture details** holds a value. */
function holdsDetails(draft: SourceDraft): boolean {
  const position = draft.captureLat.trim() !== "" || draft.captureLng.trim() !== "";
  return draft.capturedAt !== "" || position || draft.tagIds.length > 0 || draft.isGraphic;
}

/** Whether a field under **More source details** holds a value. */
function holdsMoreDetails(draft: SourceDraft): boolean {
  return (
    (draft.publisherName ?? "").trim() !== "" ||
    (draft.publisherPlatform ?? "").trim() !== "" ||
    (draft.publisherUrl ?? "").trim() !== "" ||
    (draft.license ?? "").trim() !== "" ||
    (draft.mediaCredit ?? "").trim() !== "" ||
    (draft.mediaLicense ?? "").trim() !== ""
  );
}

/**
 * One source block of an event form, in the order the event page's source block reads: the
 * file (uploaded on its own request as soon as it is picked), the title, the level and the
 * kind, then the links with their post time and archived copy (and the imagery provider check
 * on a satellite or aircraft source). **Capture details** holds the capture time, the capture
 * position (none on a document kind), the tags and the graphic flag. A `wide` editor (the lone
 * source) sets the file beside the title, level and kind once the card is wide enough, the rest
 * under both.
 *
 * The editor holds no draft state of its own: `update` patches the draft in the form's list,
 * `onPickFile` hands a picked file to the list, which uploads it, `onImportLink` hands it a
 * link whose post's file it imports, and `onCopyProofImage` one of `proofImages`, the stored proof
 * images the slot may take a copy of while it is empty. `actions` is the header's slot for the list's controls
 * (remove).
 *
 * `variant="site-source"` is a site's satellite source: its kind and level are fixed (satellite,
 * context), so neither shows, the capture time is required and sits under the title, and
 * `extra` (the source's note) closes the card in place of **Capture details**.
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
  wide = false,
  variant = "event",
  name = sourceName(index),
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
  /** The editor owns the whole section (a lone source): the file sits left of the fields once
   *  the card is wide enough. */
  wide?: boolean;
  variant?: "event" | "site-source";
  /** The card's heading, and the root of its fields' accessible names. */
  name?: string;
  /** What a site source adds after its links: the note. */
  extra?: ReactNode;
}) {
  const siteSource = variant === "site-source";
  const id = (field: string) => `${draft.key}-${field}`;
  const file = draft.file;
  const hasFile = file !== null && file.state !== "failed";
  const positionInvalid = capturePositionInvalid(draft);
  // Opens on a source that already says more than the essentials; the analyst closes it.
  const [detailsOpen, setDetailsOpen] = useState(() => holdsDetails(draft));
  const [moreOpen, setMoreOpen] = useState(() => holdsMoreDetails(draft));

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
          onRemove={() => update({ file: null })}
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
    </div>
  );

  // Required on a site source, where the zone rule reads it; optional under Capture details otherwise.
  const captured = (
    <div className="space-y-1.5">
      <FieldLabel
        {...SOURCE_FIELDS.captured_at}
        concept={siteSource ? "site_source_captured" : SOURCE_FIELDS.captured_at.concept}
        htmlFor={id("captured_at")}
        invalid={invalid.captured}
      />
      <DateTimeInput
        id={id("captured_at")}
        type="datetime-local"
        value={draft.capturedAt}
        required={siteSource}
        invalid={invalid.captured}
        onChange={(e) => update({ capturedAt: e.target.value })}
      />
    </div>
  );

  const classification = (
    <>
      <div className="space-y-1.5">
        <FieldLabel {...SOURCE_FIELDS.role} />
        <OptionSearch
          single
          aria-label={`${name} role`}
          placeholder="Search roles"
          options={ROLE_OPTIONS}
          selected={draft.role ? [draft.role] : []}
          onChange={(next) => {
            if (next[0]) update({ role: next[0] as SourceRole });
          }}
        />
      </div>

      <div className="space-y-1.5">
        <FieldLabel {...SOURCE_FIELDS.capture_device} htmlFor={id("capture_device")} />
        <OptionSearch
          single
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
    </>
  );

  const essentials = (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <FieldLabel
          {...SOURCE_FIELDS.title}
          htmlFor={id("title")}
        />
        <Input
          id={id("title")}
          // Named apart from the event's Title field and the other editors' titles.
          aria-label={`${name} title`}
          value={draft.title}
          maxLength={SOURCE_TITLE_MAX_LEN}
          onChange={(e) => update({ title: e.target.value })}
          placeholder={
            siteSource ? "For example Sentinel-2 true colour" : "For example Drone footage of the strike"
          }
        />
      </div>

      {siteSource ? captured : classification}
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
            trailing={draft.graphicLocked && <LockedHint>admin only</LockedHint>}
          />
          <Switch
            on={draft.isGraphic}
            onToggle={() => update({ isGraphic: !draft.isGraphic })}
            disabled={draft.graphicLocked}
            aria-label={`${name} graphic content`}
          />
        </div>
      </div>

      <SectionEyebrow
        as="h3"
        margin="none"
        title="More source details"
        toggle={{
          open: moreOpen,
          onToggle: () => setMoreOpen((open) => !open),
          controls: id("more-details"),
        }}
      />
      <div id={id("more-details")} hidden={!moreOpen} className="space-y-4">
        <div className="space-y-1.5">
          <FieldLabel label="Publisher name" htmlFor={id("publisher_name")} />
          <Input
            id={id("publisher_name")}
            aria-label={`${name} publisher name`}
            value={draft.publisherName ?? ""}
            onChange={(e) => update({ publisherName: e.target.value })}
            placeholder="Channel, account or outlet"
          />
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <FieldLabel label="Publisher platform" htmlFor={id("publisher_platform")} />
            <Input
              id={id("publisher_platform")}
              aria-label={`${name} publisher platform`}
              value={draft.publisherPlatform ?? ""}
              onChange={(e) => update({ publisherPlatform: e.target.value })}
              placeholder="Telegram, X, YouTube"
            />
          </div>
          <div className="space-y-1.5">
            <FieldLabel label="Publisher URL" htmlFor={id("publisher_url")} />
            <Input
              id={id("publisher_url")}
              type="url"
              aria-label={`${name} publisher URL`}
              value={draft.publisherUrl ?? ""}
              onChange={(e) => update({ publisherUrl: e.target.value })}
              placeholder="https://t.me/channel"
            />
          </div>
        </div>
        <OsaLicenseField
          id={id("license")}
          label={`${SOURCE_FIELDS.license.label}`}
          value={draft.license ?? ""}
          onChange={(license) => update({ license })}
        />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1.5">
            <FieldLabel {...SOURCE_FIELDS.media_credit} htmlFor={id("media_credit")} />
            <Input
              id={id("media_credit")}
              aria-label={`${name} media credit`}
              value={draft.mediaCredit ?? ""}
              onChange={(e) => update({ mediaCredit: e.target.value })}
              placeholder="Photographer or agency"
            />
          </div>
          <OsaLicenseField
            id={id("media_license")}
            label={SOURCE_FIELDS.media_license.label}
            value={draft.mediaLicense ?? ""}
            onChange={(mediaLicense) => update({ mediaLicense })}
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
            blank={() => ({ url: "", postedAt: "", snapshotUrl: "", stored: null })}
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
            columns={[
              {
                header: `${SOURCE_FIELDS.posted.label} (UTC)`,
                width: "13rem",
                cell: ({ index: i, row, update: updateLink }) => (
                  <DateTimeInput
                    type="datetime-local"
                    variant="compact"
                    aria-label={`${SOURCE_FIELDS.posted.label} (UTC), ${describe(i, row.url)}`}
                    title="When the file was posted at this link (UTC)"
                    value={row.postedAt}
                    onChange={(e) => updateLink({ ...row, postedAt: e.target.value })}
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

  return (
    <Card as="section" aria-label={name} dense className="@container">
      <SourceHeader name={name} actions={actions} />
      {/* A lone editor reads like the event page's lone source: once the card is 42rem wide the
          file sits left of the title, level and kind, 3:2 (`DetailCard leadBeside`), and the links
          and Capture details take the card's width under both, so a link keeps its one-row layout;
          narrower, everything stacks. */}
      <div className={cn("grid gap-4", wide && cn(LEAD_BESIDE_SPLIT, "@2xl:gap-x-5"))}>
        {fileSlot}
        {essentials}
        <div className={cn(wide && "@2xl:col-span-2")}>{rest}</div>
      </div>
    </Card>
  );
}
