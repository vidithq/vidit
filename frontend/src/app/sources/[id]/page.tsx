"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Copy, Link2, SquarePen } from "lucide-react";

import { WithheldBanner } from "@/components/WithheldBanner";
import { caseItem, eventItem } from "@/components/items";
import { OsaExportMenu } from "@/components/osa/OsaExportMenu";
import { useReportContent } from "@/components/report/useReportContent";
import { ShareControl } from "@/components/share/ShareControl";
import { SourceBlock } from "@/components/sources/SourceBlock";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { CopyButton } from "@/components/ui/CopyButton";
import { DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { IconLink } from "@/components/ui/IconLink";
import { Item } from "@/components/ui/Item";
import { PageColumns, PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { META_LINE, TAPPABLE_HOVER } from "@/components/ui/styles";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { useMutation } from "@/hooks/useMutation";
import { cn } from "@/lib/cn";
import { formatDate, safeHostname } from "@/lib/format";
import { downloadSourceOsa } from "@/lib/osa";
import { profileHref, sourceEditHref, sourceHref } from "@/lib/routes";
import {
  deleteStandaloneSource,
  sourceCitationLabel,
  sourceDisplayTitle,
  sourceWriteError,
  type StandaloneSourceDetail,
} from "@/lib/sources";

const CITED_PREVIEW_LIMIT = 5;

export default function SourcePage() {
  const params = useParams();
  const router = useRouter();
  const { user } = useAuth();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: source, error, refetch } = useApiResource<StandaloneSourceDetail>(
    id ? `/sources/${encodeURIComponent(id)}` : null,
  );

  const [showAllCited, setShowAllCited] = useState(false);
  const { copied: shaCopied, copy: copySha } = useCopyToClipboard();
  const report = useReportContent("source", id);

  const remove = useMutation(() => deleteStandaloneSource(id), {
    fallback: "Failed to delete the source",
    onError: sourceWriteError,
    onSuccess: () => router.push(profileHref(source?.owner.username ?? user?.username ?? "")),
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
      <ShareControl path={sourceHref(source.id)} title={displayTitle} />
      <OsaExportMenu
        iconOnly
        onExport={(format) => downloadSourceOsa(source.id, format)}
      />
      {!isOwner && report.trigger}
      {source.can_edit && (
        <>
          <IconLink
            href={sourceEditHref(source.id)}
            label="Edit this source"
            icon={<SquarePen size={14} />}
          />
          <ConfirmButton
            icon
            label="Delete this source"
            disabled={remove.loading}
            onConfirm={remove.run}
          />
        </>
      )}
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

      {source.matching_copies.length > 0 && (
        <section>
          <SectionEyebrow title={`Matching copies (${source.matching_copies.length})`} />
          <div className="space-y-2">
            {source.matching_copies.map((copy) => {
              const copyHost =
                copy.host ?? (copy.links[0]?.url ? safeHostname(copy.links[0].url) : null);
              const copyTitle = sourceDisplayTitle(copy);
              const copyCitations = sourceCitationLabel(
                copy.event_citation_count,
                copy.case_citation_count,
              );
              return (
                <Link
                  key={copy.id}
                  href={sourceHref(copy.id)}
                  className={cn(
                    "block space-y-1.5 rounded-md border border-neutral-800 bg-neutral-900 p-3",
                    TAPPABLE_HOVER,
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="min-w-0 text-sm font-medium text-neutral-100 [overflow-wrap:anywhere]">
                      {copyTitle}
                    </span>
                    <Pill tone="neutral">{copyCitations}</Pill>
                  </div>
                  <p className={cn(META_LINE, "flex-wrap gap-x-1.5")}>
                    <span>{copy.owner.username}</span>
                    {copyHost && copyHost !== copyTitle && (
                      <>
                        <span aria-hidden>·</span>
                        <span>{copyHost}</span>
                      </>
                    )}
                    {copy.created_at && (
                      <>
                        <span aria-hidden>·</span>
                        <span>{formatDate(copy.created_at)}</span>
                      </>
                    )}
                  </p>
                  {copy.match_reason && (
                    <p className="text-xs text-neutral-400">{copy.match_reason}</p>
                  )}
                </Link>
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
        </span>
      }
      stickyActions={actions}
    >
      {source.hidden_at && <WithheldBanner since={source.hidden_at} noun="source" />}
      {!isOwner && report.panel}
      {remove.error && <ErrorNotice error={remove.error} />}

      <PageColumns stickySide main={main} side={side} />
    </PageShell>
  );
}
