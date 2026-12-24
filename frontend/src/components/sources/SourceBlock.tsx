"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { CoordinateValue } from "@/components/records/CoordinateActions";
import { DraftPill } from "@/components/records/RecordBadges";
import { RECORD_SECTIONS } from "@/components/records/SectionHeader";
import { OsaExportMenu } from "@/components/osa/OsaExportMenu";
import { ArchivedCopies, linkDescription } from "@/components/sources/ArchivedCopies";
import { DetailCard, DetailPills, DetailRow } from "@/components/ui/DetailRow";
import { MediaGallery } from "@/components/ui/MediaGallery";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { LIST_TILE } from "@/components/ui/form-styles";
import { TAPPABLE_HOVER } from "@/components/ui/styles";

import { cn } from "@/lib/cn";
import { formatClip } from "@/lib/clips";
import { formatDate, formatInstant, formatInstantOrDate, safeHostname } from "@/lib/format";
import { downloadSourceOsa } from "@/lib/osa";
import { sourceHref } from "@/lib/routes";
import {
  captureDeviceLabel,
  isEvidenceRole,
  ROLE_LABELS,
  SOURCE_FIELDS,
  sourceName,
  type Source,
} from "@/lib/sources";

import { SourcesRow } from "./SourcesRow";

// Historical version snapshots assign synthetic `v<N>-<index>` ids rather than persisted source ids.
const SNAPSHOT_SOURCE_ID_RE = /^v\d+-\d+$/;

/**
 * One source of an event on a reading surface, read like the event's Details card: its title (or
 * position name when untitled) in the header, its file (behind its own graphic gate when this
 * source is flagged) or a *No file* box, then one row each for role, capture device (with the
 * file's kind), links, post time, capture time, capture position and tags, in the order of the
 * editor's fields. A row with no value drops out. A context source without a file has no file area
 * at all: a URL alone (an article, a statement) is no gap.
 *
 * `compact` is the map panel's density: `thumbnail` media and bare rows in a `LIST_TILE`.
 * `wide` is for a block that owns the whole sources area: the file grows and sits left of the
 * rows once the card is wide enough. Passing `href` makes the card clickable with a stretched
 * cover link while interactive children stay lifted at `z-20`. A site's source adds its own rows
 * as `children` and its map control as `actions`, which head the card under its name like a source
 * editor's.
 */
export function SourceBlock({
  source,
  index,
  alt,
  compact = false,
  wide = false,
  name = sourceName(index),
  subtitle,
  href,
  actions,
  hideHeader = false,
  hideExport = false,
  linkToSource = true,
  poster,
  roleControl,
  clipsControl,
  className,
  children,
}: {
  source: Source;
  /** Position in the event's source order, for the names ("Source 2"). */
  index: number;
  /** Alt text for an image file (the event title). */
  alt: string;
  compact?: boolean;
  wide?: boolean;
  /** The card's accessible name, and its fallback heading when the source has no title. */
  name?: string;
  /** Optional line rendered under the heading in `SourceHeader`. */
  subtitle?: ReactNode;
  /** Optional link target covering the card with a stretched link. */
  href?: string;
  /** Controls on the card, in a header with its name (`SourceHeader`). */
  actions?: ReactNode;
  /** Suppresses the card header (e.g. on `/sources/[id]`, where `PageShell`'s h1 shows the title). */
  hideHeader?: boolean;
  /** Suppresses the per-card OSA export icon (e.g. on `/sources/[id]`, where the page header carries it). */
  hideExport?: boolean;
  /** Links persisted sources to `/sources/[id]` unless disabled or overridden by `href`. */
  linkToSource?: boolean;
  /** Optional poster image URL for video tiles. */
  poster?: string;
  /** Sets the role in place of reading it, in a form that cites the source as it stands. */
  roleControl?: ReactNode;
  /** Sets the cited clips in place of reading them, in a form that cites the source as it stands. */
  clipsControl?: ReactNode;
  className?: string;
  /** More rows, after the source's own. */
  children?: ReactNode;
}) {
  const heading = source.title?.trim() || name;
  const isPersisted = Boolean(source.id) && !SNAPSHOT_SOURCE_ID_RE.test(source.id);
  const resolvedHref = href ?? (linkToSource && isPersisted ? sourceHref(source.id) : undefined);
  const cover = resolvedHref ? (
    <Link
      href={resolvedHref}
      aria-label={heading}
      className="absolute inset-0 z-10 m-0 rounded-[inherit] border-0"
    />
  ) : null;
  const mediaGallery =
    source.media === null && !isEvidenceRole(source.role) ? null : (
      <MediaGallery
        media={source.media}
        alt={alt}
        compact={compact}
        isGraphic={source.is_graphic}
        grow={wide}
        poster={poster}
        clips={source.clips}
      />
    );
  const file =
    mediaGallery && source.media ? (
      <div className="relative z-20">{mediaGallery}</div>
    ) : (
      mediaGallery
    );
  const rows = (
    <>
      <SourceRows
        source={source}
        name={name}
        compact={compact}
        roleControl={roleControl}
        clipsControl={clipsControl}
      />
      {children}
    </>
  );
  const draftPill = source.is_draft && !source.head_id ? <DraftPill /> : null;
  if (compact) {
    const compactActions =
      draftPill || actions ? (
        <>
          {draftPill}
          {actions}
        </>
      ) : null;
    return (
      <section
        aria-label={name}
        className={cn(LIST_TILE, "relative space-y-2 text-sm", resolvedHref && TAPPABLE_HOVER)}
      >
        {cover}
        {!hideHeader && (
          <SourceHeader as="h4" name={heading} subtitle={subtitle} actions={compactActions} />
        )}
        {file}
        {rows}
      </section>
    );
  }
  const canExport =
    !hideExport &&
    isPersisted &&
    (source.links.length > 0 || source.media !== null);
  const exportAction = canExport ? (
    <OsaExportMenu
      iconOnly
      label={`Export ${name}`}
      onExport={(format) => downloadSourceOsa(source.id, format)}
    />
  ) : null;
  const headerActions =
    draftPill || exportAction || actions ? (
      <>
        {draftPill}
        {exportAction}
        {actions}
      </>
    ) : null;
  return (
    <DetailCard
      label={name}
      cover={cover}
      header={!hideHeader && <SourceHeader name={heading} subtitle={subtitle} actions={headerActions} />}
      lead={file}
      leadBeside={wide}
      className={cn(resolvedHref && "relative", resolvedHref && TAPPABLE_HOVER, className)}
    >
      {rows}
    </DetailCard>
  );
}

/** On a reading surface, a source that cites an earlier version: its version, and the current
 *  version, which links to that version's page. Null on a current version. */
export function sourceVersionPills(source: Source): ReactNode {
  if (!source.head_id || source.current_version_no === null) return null;
  return (
    <>
      {source.version_no === 0 ? (
        <DraftPill />
      ) : (
        <Pill tone="neutral">Version {source.version_no}</Pill>
      )}
      <Link href={sourceHref(source.head_id)} className="inline-flex rounded-full">
        <Pill tone="warning">Version {source.current_version_no} is current</Pill>
      </Link>
    </>
  );
}

/** A source card's header: its title (or editable title field), then its controls at the right
 *  end. A source block and a source editor share it. */
export function SourceHeader({
  as: Heading = "h3",
  name,
  subtitle,
  titleField,
  actions,
}: {
  as?: "h3" | "h4";
  name?: string;
  subtitle?: ReactNode;
  titleField?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header
      className={cn(
        "flex flex-wrap justify-between gap-2",
        subtitle ? "items-start" : "items-center",
      )}
    >
      {titleField ? (
        <div className="min-w-0 flex-1 basis-44">{titleField}</div>
      ) : subtitle ? (
        <div className="min-w-0 space-y-0.5">
          <Heading className="text-sm font-medium text-neutral-200 [overflow-wrap:anywhere]">
            {name}
          </Heading>
          {subtitle}
        </div>
      ) : (
        <Heading className="min-w-0 text-sm font-medium text-neutral-200 [overflow-wrap:anywhere]">
          {name}
        </Heading>
      )}
      {actions && (
        <div className="relative z-20 flex shrink-0 flex-wrap items-center gap-1">{actions}</div>
      )}
    </header>
  );
}

function SourceRows({
  source,
  name,
  compact,
  roleControl,
  clipsControl,
}: {
  source: Source;
  name: string;
  compact: boolean;
  roleControl?: ReactNode;
  clipsControl?: ReactNode;
}) {
  const captureDevice = source.capture_device ? captureDeviceLabel(source) : null;
  const position = source.capture_position;
  const clips = source.clips;
  return (
    <>
      {(roleControl || source.role) && (
        <DetailRow {...SOURCE_FIELDS.role} compact={compact} align="center">
          {roleControl ?? (source.role && <Pill tone="neutral">{ROLE_LABELS[source.role]}</Pill>)}
        </DetailRow>
      )}
      {(clipsControl || (clips && clips.length > 0)) && (
        <DetailRow {...SOURCE_FIELDS.clips} compact={compact} align="center">
          {clipsControl ? (
            <div className="relative z-20 ml-auto">{clipsControl}</div>
          ) : (
            <div className="flex flex-wrap justify-end gap-1">
              {clips!.map((clip, i) => (
                <Pill
                  key={`${clip.start_s}-${clip.end_s}-${i}`}
                  tone="neutral"
                  className="tabular-nums"
                >
                  {formatClip(clip)}
                </Pill>
              ))}
            </div>
          )}
        </DetailRow>
      )}
      {captureDevice && (
        <DetailRow {...SOURCE_FIELDS.capture_device} compact={compact} value={captureDevice} />
      )}
      <LinksRow source={source} name={name.charAt(0).toLowerCase() + name.slice(1)} compact={compact} />
      <PostedRow source={source} compact={compact} />
      <CapturedRow source={source} compact={compact} />
      {position && (
        <DetailRow
          {...SOURCE_FIELDS.capture_position}
          compact={compact}
          align="center"
          wrapLabel
        >
          <div className="relative z-20 ml-auto shrink-0">
            <CoordinateValue lat={position.lat} lng={position.lng} compact />
          </div>
        </DetailRow>
      )}
      {source.tags.length > 0 && (
        <DetailRow {...SOURCE_FIELDS.tags} compact={compact} align="start">
          <DetailPills items={source.tags} compact={compact} />
        </DetailRow>
      )}
    </>
  );
}

/** A source's links, each with its archived copy. */
function LinksRow({
  source,
  name,
  compact,
}: {
  source: Source;
  name: string;
  compact: boolean;
}) {
  const links = source.links;
  if (links.length === 0) return null;
  return (
    <DetailRow
      {...SOURCE_FIELDS.links}
      label={`${SOURCE_FIELDS.links.label} (${links.length})`}
      compact={compact}
      align="start"
    >
      <ul className="relative z-20 space-y-1.5 text-right" aria-label={`Links of ${name}`}>
        {links.map((link, i) => (
          <li key={link.url} className="flex items-center justify-end">
            <SourceLabel url={link.url} variant="link" className="text-sm" />
            <ArchivedCopies
              copy={link.archived}
              describes={linkDescription(name, safeHostname(link.url), i, links.length)}
            />
          </li>
        ))}
      </ul>
    </DetailRow>
  );
}

const postedText = (link: Source["links"][number]): string => {
  if (!link.posted_at) return "Unknown";
  return link.posted_at_precision === "day"
    ? formatDate(link.posted_at)
    : formatInstant(link.posted_at);
};

/** When the file went up at each link, apart from the capture time under it. Omitted when no link
 *  has a post time. Links with identical formatted post text read as one value; otherwise each
 *  line names its link's host. */
function PostedRow({ source, compact }: { source: Source; compact: boolean }) {
  const links = source.links;
  if (links.length === 0 || links.every((link) => link.posted_at === null)) return null;
  const labels = links.map(postedText);
  if (new Set(labels).size === 1) {
    return <DetailRow {...SOURCE_FIELDS.posted} compact={compact} value={labels[0]} />;
  }
  return (
    <DetailRow {...SOURCE_FIELDS.posted} compact={compact} align="start">
      <ul className={cn("space-y-1.5 text-right text-neutral-200 [overflow-wrap:anywhere]", !compact && "text-sm")}>
        {links.map((link, i) => (
          <li key={link.url}>
            {safeHostname(link.url)} · {labels[i]}
          </li>
        ))}
      </ul>
    </DetailRow>
  );
}

function CapturedRow({ source, compact }: { source: Source; compact: boolean }) {
  if (!source.captured_at) return null;
  return (
    <DetailRow
      {...SOURCE_FIELDS.captured_at}
      compact={compact}
      value={formatInstantOrDate(source.captured_at)}
    />
  );
}

/** What a caller adds to one block of `SourceBlocks`: a site source's name, rows and map control. */
export type SourceBlockExtras = Pick<
  Parameters<typeof SourceBlock>[0],
  "name" | "href" | "linkToSource" | "hideExport" | "poster" | "actions" | "className" | "children"
>;

/**
 * An event's sources in the order the API serves them: a `SourcesRow` on the page, a lone source
 * taking the whole row as a `wide` block; a vertical stack under a **Sources** eyebrow in the map
 * panel. A site page passes its sources with each block's `extras`.
 */
export function SourceBlocks<S extends Source>({
  sources,
  alt,
  compact = false,
  actions,
  extras,
}: {
  sources: S[];
  alt: string;
  compact?: boolean;
  actions?: ReactNode;
  extras?: (source: S) => SourceBlockExtras;
}) {
  const blocks = sources.map((source, index) => (
    <SourceBlock
      key={source.id}
      source={source}
      index={index}
      alt={alt}
      compact={compact}
      wide={!compact && sources.length === 1}
      {...extras?.(source)}
    />
  ));
  const empty = <p className="text-sm text-neutral-500 italic">No source yet</p>;
  if (!compact) {
    return (
      <SourcesRow count={sources.length} actions={actions}>
        {sources.length === 0 ? empty : blocks}
      </SourcesRow>
    );
  }
  const { title, concept } = RECORD_SECTIONS.sources;
  return (
    <div className="space-y-2">
      <SectionEyebrow as="h3" margin="none" title={title} concept={concept} />
      {sources.length === 0 ? empty : blocks}
    </div>
  );
}
