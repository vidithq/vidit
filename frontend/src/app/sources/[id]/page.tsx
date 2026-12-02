"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Copy, Link2, SquarePen } from "lucide-react";

import { WithheldBanner } from "@/components/WithheldBanner";
import { caseItem, eventItem, sourceItem } from "@/components/items";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { SourceBlock } from "@/components/sources/SourceBlock";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Button } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { CopyButton } from "@/components/ui/CopyButton";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { IconLink } from "@/components/ui/IconLink";
import { Item } from "@/components/ui/Item";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { countLabel, formatDate } from "@/lib/format";
import { downloadSourceOsa } from "@/lib/osa";
import { sourceEditHref, sourceHref } from "@/lib/routes";
import {
  sourceDisplayTitle,
  type StandaloneSourceDetail,
} from "@/lib/sources";

const CITED_PREVIEW_LIMIT = 5;

function citedBy(count: number): string {
  if (count === 0) return "No events cite it";
  return `${countLabel(count, "event")} ${count === 1 ? "cites" : "cite"} it`;
}

export default function SourcePage() {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: source, error, refetch } = useApiResource<StandaloneSourceDetail>(
    id ? `/sources/${encodeURIComponent(id)}` : null,
  );

  const [showAllCited, setShowAllCited] = useState(false);
  const { copied: shaCopied, copy: copySha } = useCopyToClipboard();
  const report = useReportContent("source", id);

  if (error) {
    return (
      <PageError
        error={error}
        onRetry={refetch}
        backHref="/search?type=source"
        backLabel="Back to search"
      />
    );
  }
  if (!source) return <PageLoading />;

  const isOwner = source.can_edit;
  const displayTitle = sourceDisplayTitle(source);

  const citedRows = [
    ...source.cited_events.map((ev) => ({
      key: `event:${ev.id}`,
      item: eventItem(ev),
    })),
    ...source.cited_cases.map((c) => ({
      key: `case:${c.id}`,
      item: caseItem(c),
    })),
  ];
  const visibleCited = showAllCited ? citedRows : citedRows.slice(0, CITED_PREVIEW_LIMIT);

  const sha = source.media?.sha256 ?? null;

  const actions = (
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      {source.can_edit && (
        <IconLink
          href={sourceEditHref(source.id)}
          label="Edit this source"
          icon={<SquarePen size={14} />}
        />
      )}
      <ShareControl
        path={sourceHref(source.id)}
        onExport={(format) => downloadSourceOsa(source.id, format)}
      />
      {!isOwner && report.trigger}
    </div>
  );

  const main = (
    <section>
      <SectionEyebrow title="Source" />
      <SourceBlock
        source={source}
        index={0}
        alt={displayTitle}
        wide
        hideHeader
        hideExport
        linkToSource={false}
      >
        {sha && (
          <DetailRow label="SHA-256" align="center">
            <span className="inline-flex items-center gap-1 font-mono text-xs text-neutral-200">
              <span title={sha}>
                {sha.slice(0, 10)}…{sha.slice(-6)}
              </span>
              <CopyButton
                label="Copy SHA-256"
                announce="SHA-256 copied"
                icon={<Copy size={14} />}
                copied={shaCopied}
                onClick={() => void copySha(sha)}
              />
            </span>
          </DetailRow>
        )}
        <DetailRow label="Added" value={formatDate(source.created_at)} />
      </SourceBlock>
    </section>
  );

  const side = (
    <>
      <section>
        <SectionEyebrow
          title={citedRows.length > 0 ? `Cited by (${citedRows.length})` : "Cited by"}
        />
        {citedRows.length === 0 ? (
          <Card dense>
            <p className="text-sm text-neutral-500">Not cited by any event or case yet.</p>
          </Card>
        ) : (
          <div className="space-y-2">
            {visibleCited.map(({ key, item }) => (
              <Item key={key} variant="list" {...item} />
            ))}
            {!showAllCited && citedRows.length > CITED_PREVIEW_LIMIT && (
              <div className="flex justify-center pt-1">
                <Button
                  action="more"
                  variant="ghost"
                  onClick={() => setShowAllCited(true)}
                >
                  Show more
                </Button>
              </div>
            )}
          </div>
        )}
      </section>

      {!source.head_id && source.versions.length > 1 && (
        <section>
          <SectionEyebrow title="Versions" />
          <DetailCard>
            {source.versions.map((version) => (
              <DetailRow key={version.id} label={`Version ${version.version_no}`} align="center">
                <span className="flex flex-wrap items-center justify-end gap-2 text-sm text-neutral-200">
                  <span>{formatDate(version.updated_at)}</span>
                  <span className="text-neutral-500">{citedBy(version.event_citation_count)}</span>
                  {version.id === source.id ? (
                    <Pill tone="neutral">Current version</Pill>
                  ) : (
                    <Link href={sourceHref(version.id)} className={TEXT_LINK}>
                      View
                    </Link>
                  )}
                </span>
              </DetailRow>
            ))}
          </DetailCard>
        </section>
      )}

      {source.matching_copies.length > 0 && (
        <section>
          <SectionEyebrow title={`Matching copies (${source.matching_copies.length})`} />
          <div className="space-y-2">
            {source.matching_copies.map((copy) => {
              const item = sourceItem(copy);
              return (
                <Item
                  key={copy.id}
                  variant="list"
                  {...item}
                  extra={[...(item.extra ?? []), copy.match_reason]}
                />
              );
            })}
          </div>
        </section>
      )}
    </>
  );

  return (
    <PageShell
      column="wide"
      headerSide={null}
      back
      backFallback="/search?type=source"
      title={displayTitle}
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <AuthorByline author={source.owner} avatar />
          <Pill tone="neutral" icon={<Link2 size={11} />}>
            Source
          </Pill>
          {!source.head_id && source.version_no > 1 && (
            <Pill tone="neutral">Version {source.version_no}</Pill>
          )}
        </span>
      }
      stickyActions={actions}
    >
      {source.hidden_at && <WithheldBanner since={source.hidden_at} noun="source" />}
      {source.head_id && (
        <Callout className="rounded-md">
          Version {source.version_no} of this source.{" "}
          <Link href={sourceHref(source.head_id)} className={TEXT_LINK}>
            View the current version
          </Link>
          .
        </Callout>
      )}
      {!isOwner && report.panel}

      <PageColumns stickySide main={main} side={side} />
    </PageShell>
  );
}
