"use client";

import { useParams } from "next/navigation";

import { VersionHistory } from "@/components/records/VersionHistory";
import { VersionRow } from "@/components/records/VersionRow";
import { PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { useApiResource } from "@/hooks/useApiResource";
import { sourceHref } from "@/lib/routes";
import {
  sourceDisplayTitle,
  sourceVersioned,
  sourceVersions,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import { versionChangeSummary } from "@/lib/versions";

export default function SourceHistoryPage() {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: source, error, refetch } = useApiResource<StandaloneSourceDetail>(
    id ? `/sources/${encodeURIComponent(id)}` : null,
  );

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

  const record = sourceVersioned(source);

  return (
    <PageShell
      back
      backFallback={sourceHref(source.head_id ?? source.id)}
      title="Version history"
      subtitle={sourceDisplayTitle(source)}
    >
      <VersionHistory>
        {sourceVersions(source).map((version) => (
          <VersionRow
            key={version.number}
            record={record}
            version={version}
            summary={versionChangeSummary(version, { 0: "Draft", 1: "Published" })}
          />
        ))}
      </VersionHistory>
    </PageShell>
  );
}
