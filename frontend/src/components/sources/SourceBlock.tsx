"use client";

import { CoordinateValue } from "@/components/event/CoordinateActions";
import { EVENT_SECTIONS } from "@/components/event/EventLayout";
import { OsaExportMenu } from "@/components/osa/OsaExportMenu";
import { OsaLicenseValue } from "@/components/osa/OsaMetadata";
import { ArchivedCopies, linkDescription } from "@/components/sources/ArchivedCopies";
import { DetailCard, DetailPills, DetailRow } from "@/components/ui/DetailRow";
import { MediaGallery } from "@/components/ui/MediaGallery";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { LIST_TILE } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";
import { formatInstant, formatInstantOrDate, parseHttp, safeHostname } from "@/lib/format";
import { downloadSourceOsa } from "@/lib/osa";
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
 * One source of an event on a reading surface, read like the event's Details card: its file
 * (behind its own graphic gate when this source is flagged) or a *No file* box, then one row
 * each for the title, level, kind (with the file's kind), links, post time, capture time, capture
 * position and tags, the order of the editor's fields. A row with no value drops out. A context source
 * without a file has no file area at all: a URL alone (an article, a statement) is no gap.
 *
 * `compact` is the map panel's density: `thumbnail` media and bare rows in a `LIST_TILE`.
 * `wide` is for a block that owns the whole sources area: the file grows and sits left of the
 * rows once the card is wide enough. A site's source adds its own rows as `children` and its map
 * control as `actions`, which head the card under its name like a source editor's.
 */
export function SourceBlock({
  source,
  index,
  alt,
  compact = false,
  wide = false,
  name = sourceName(index),
  actions,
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
  /** The card's accessible name, and its visible title when `actions` head the card. */
  name?: string;
  /** Controls on the card, in a header with its name (`SourceHeader`). */
  actions?: ReactNode;
  className?: string;
  /** More rows, after the source's own. */
  children?: ReactNode;
}) {
  const file = source.media === null && !isEvidenceRole(source.role) ? null : (
    <MediaGallery
      media={source.media}
      alt={alt}
      compact={compact}
      isGraphic={source.is_graphic}
      grow={wide}
    />
  );
  const rows = (
    <>
      <SourceRows source={source} name={name} compact={compact} />
      {children}
    </>
  );
  if (compact) {
    return (
      <section aria-label={name} className={cn(LIST_TILE, "space-y-2 text-sm")}>
        {file}
        {rows}
      </section>
    );
  }
  const canExport =
    Boolean(source.id) &&
    !SNAPSHOT_SOURCE_ID_RE.test(source.id) &&
    (source.links.length > 0 || source.media !== null);
  const exportAction = canExport ? (
    <OsaExportMenu
      iconOnly
      label={`Export ${name}`}
      onExport={(format) => downloadSourceOsa(source.id, format)}
    />
  ) : null;
  const headerActions =
    exportAction || actions ? (
      <>
        {exportAction}
        {actions}
      </>
    ) : null;
  return (
    <DetailCard
      label={name}
      header={headerActions && <SourceHeader name={name} actions={headerActions} />}
      lead={file}
      leadBeside={wide}
      className={className}
    >
      {rows}
    </DetailCard>
  );
}

/** A source card's header: its name, then its controls at the right end. A source editor and a
 *  site's source block share it. */
export function SourceHeader({ name, actions }: { name: string; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-medium text-neutral-200">{name}</h3>
      <div className="flex flex-wrap items-center gap-1">{actions}</div>
    </header>
  );
}

function SourceRows({
  source,
  name,
  compact,
}: {
  source: Source;
  name: string;
  compact: boolean;
}) {
  const captureDevice = captureDeviceLabel(source);
  const position = source.capture_position;
  return (
    <>
      {source.title && <DetailRow {...SOURCE_FIELDS.title} value={source.title} compact={compact} />}
      {source.role && (
        <DetailRow {...SOURCE_FIELDS.role} compact={compact} align="center">
          <Pill tone="neutral">{ROLE_LABELS[source.role]}</Pill>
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
          <CoordinateValue lat={position.lat} lng={position.lng} compact />
        </DetailRow>
      )}
      {source.tags.length > 0 && (
        <DetailRow {...SOURCE_FIELDS.tags} compact={compact} align="start">
          <DetailPills items={source.tags} compact={compact} />
        </DetailRow>
      )}
      {source.publisher && (
        <DetailRow {...SOURCE_FIELDS.publisher} compact={compact}>
          <span
            className={cn(
              "text-right text-neutral-200 [overflow-wrap:anywhere]",
              !compact && "text-sm",
            )}
          >
            {source.publisher.url && parseHttp(source.publisher.url) ? (
              <OutboundLink href={source.publisher.url} className={TEXT_LINK}>
                {source.publisher.name}
              </OutboundLink>
            ) : (
              source.publisher.name
            )}
            {source.publisher.platform && (
              <span className="text-neutral-400"> · {source.publisher.platform}</span>
            )}
          </span>
        </DetailRow>
      )}
      {source.license && (
        <DetailRow {...SOURCE_FIELDS.license} compact={compact}>
          <OsaLicenseValue license={source.license} compact={compact} />
        </DetailRow>
      )}
      {source.media?.credit && (
        <DetailRow
          {...SOURCE_FIELDS.media_credit}
          compact={compact}
          value={source.media.credit}
        />
      )}
      {source.media?.license && (
        <DetailRow {...SOURCE_FIELDS.media_license} compact={compact}>
          <OsaLicenseValue license={source.media.license} compact={compact} />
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
      <ul className="space-y-1.5 text-right" aria-label={`Links of ${name}`}>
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

const postedText = (postedAt: string | null): string =>
  postedAt ? formatInstantOrDate(postedAt) : "Unknown";

/** When the file went up at each link, apart from the capture time under it. Links posted at the
 *  same time read as one value; otherwise each line names its link's host. */
function PostedRow({ source, compact }: { source: Source; compact: boolean }) {
  const links = source.links;
  if (links.length === 0) return null;
  const times = new Set(links.map((link) => link.posted_at));
  if (times.size === 1) {
    return <DetailRow {...SOURCE_FIELDS.posted} compact={compact} value={postedText(links[0].posted_at)} />;
  }
  return (
    <DetailRow {...SOURCE_FIELDS.posted} compact={compact} align="start">
      <ul className={cn("space-y-1.5 text-right text-neutral-200 [overflow-wrap:anywhere]", !compact && "text-sm")}>
        {links.map((link) => (
          <li key={link.url}>
            {safeHostname(link.url)} · {postedText(link.posted_at)}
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
      value={formatInstant(source.captured_at)}
    />
  );
}

/** What a caller adds to one block of `SourceBlocks`: a site source's name, rows and map control. */
export type SourceBlockExtras = Pick<
  Parameters<typeof SourceBlock>[0],
  "name" | "actions" | "className" | "children"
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
  extras,
}: {
  sources: S[];
  alt: string;
  compact?: boolean;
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
    return <SourcesRow count={sources.length}>{sources.length === 0 ? empty : blocks}</SourcesRow>;
  }
  const { title, concept } = EVENT_SECTIONS.sources;
  return (
    <div className="space-y-2">
      <SectionEyebrow as="h3" margin="none" title={title} concept={concept} />
      {sources.length === 0 ? empty : blocks}
    </div>
  );
}
