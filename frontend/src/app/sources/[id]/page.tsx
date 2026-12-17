"use client";

import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Copy, Crosshair, SquarePen } from "lucide-react";

import { WithheldBanner } from "@/components/WithheldBanner";
import { useTakedown } from "@/components/admin/useTakedown";
import { caseItem, eventItem } from "@/components/items";
import { DraftPill, RecordSubtitle } from "@/components/records/RecordBadges";
import { useReportContent } from "@/components/report/useReportContent";
import { VersionBanner } from "@/components/records/VersionBanner";
import { VersionSelector } from "@/components/records/VersionSelector";
import { ShareControl } from "@/components/share/ShareControl";
import { SourceBlock } from "@/components/sources/SourceBlock";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CopyButton } from "@/components/ui/CopyButton";
import { DetailRow } from "@/components/ui/DetailRow";
import { FieldError } from "@/components/ui/ErrorNotice";
import { IconLink } from "@/components/ui/IconLink";
import { Item } from "@/components/ui/Item";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { useMutation } from "@/hooks/useMutation";
import { formatDate } from "@/lib/format";
import { downloadSourceOsa } from "@/lib/osa";
import { assistHref, sourceEditHref, sourceHref } from "@/lib/routes";
import {
  duplicateSource,
  isForeignSource,
  sourceDisplayTitle,
  sourceVersion,
  sourceVersioned,
  type SourceDetail,
} from "@/lib/sources";

const CITED_PREVIEW_LIMIT = 5;

export default function SourcePage() {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: source, error, refetch } = useApiResource<SourceDetail>(
    id ? `/sources/${encodeURIComponent(id)}` : null,
  );

  const [showAllCited, setShowAllCited] = useState(false);
  const { copied: shaCopied, copy: copySha } = useCopyToClipboard();
  const report = useReportContent("source", id);
  const router = useRouter();
  const username = useOptionalAuth()?.user?.username ?? null;
  const { enabled: assistEnabled } = useAssistConfig();
  const duplicate = useMutation(() => duplicateSource(id), {
    fallback: "Failed to duplicate the source.",
    onSuccess: (created) => router.push(sourceHref(created.id)),
  });
  const takedown = useTakedown({
    kind: "source",
    id,
    withheld: source?.hidden_at != null,
    onChanged: refetch,
  });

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

  const superseded = source.head_id !== null;
  const isOwner = username !== null && !isForeignSource(source, username);
  const canDuplicate = isForeignSource(source, username) && !source.hidden_at;
  const canAssist =
    username !== null &&
    assistEnabled &&
    !source.hidden_at &&
    (source.media !== null || source.links.length > 0);
  const versioned = sourceVersioned(source);
  const displayTitle = sourceDisplayTitle(source);

  const citedRows = [
    ...source.cited_events.map((ev) => ({
      key: `event:${ev.id}`,
      item: {
        ...eventItem(ev),
        extra:
          ev.cited_version_no === source.version_no
            ? undefined
            : [ev.cited_version_no === 0 ? "Cites draft" : `Cites version ${ev.cited_version_no}`],
      },
    })),
    ...source.cited_cases.map((c) => ({
      key: `case:${c.id}`,
      item: caseItem(c),
    })),
  ];
  const visibleCited = showAllCited ? citedRows : citedRows.slice(0, CITED_PREVIEW_LIMIT);

  const sha = source.media?.sha256 ?? null;

  const selector =
    !superseded && source.is_draft && source.versions.length <= 1 ? null : (
      <VersionSelector record={versioned} selected={source.version_no} />
    );
  const actions = superseded ? (
    selector
  ) : (
    <div className="flex flex-wrap items-center justify-end gap-1.5">
      {selector}
      {canAssist && (
        <IconLink
          href={assistHref({ sourceKind: "source", sourceId: source.id })}
          label="Geolocate with Assist"
          icon={<Crosshair size={14} />}
        />
      )}
      {canDuplicate && (
        <Button
          icon
          action="duplicate"
          variant="ghost"
          aria-label="Duplicate to my sources"
          disabled={duplicate.loading}
          onClick={() => void duplicate.run()}
        />
      )}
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
      {takedown.control}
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
  );

  return (
    <PageShell
      column="wide"
      headerSide={null}
      back
      backFallback="/search?type=source"
      title={displayTitle}
      subtitle={
        <RecordSubtitle
          byline={<AuthorByline author={source.owner} avatar />}
          kind="source"
          badges={source.is_draft ? <DraftPill /> : null}
        />
      }
      stickyActions={actions}
    >
      {source.hidden_at && <WithheldBanner since={source.hidden_at} noun="source" />}
      {superseded && (
        <VersionBanner
          record={versioned}
          version={sourceVersion(source)}
          verb={
            source.version_no === 0
              ? "imported"
              : source.version_no === 1
                ? "published"
                : "edited"
          }
          lead={source.version_no === 0 ? "The draft this source was published from" : undefined}
        />
      )}
      {!superseded && !isOwner && report.panel}
      {duplicate.error && <FieldError alert>{duplicate.error}</FieldError>}
      {takedown.error && <FieldError alert>{takedown.error}</FieldError>}

      <PageColumns stickySide main={main} side={side} />
    </PageShell>
  );
}
