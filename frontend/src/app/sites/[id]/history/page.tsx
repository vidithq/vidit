"use client";

import { useVersionHistory } from "@/hooks/useVersionPage";
import { VersionGate } from "@/components/records/VersionGate";
import { VersionHistory } from "@/components/records/VersionHistory";
import { VersionRow } from "@/components/records/VersionRow";
import { PageShell } from "@/components/ui/PageShell";
import {
  sitePath,
  siteVersioned,
  siteVersions,
  siteVersionsPath,
  type Site,
  type SiteVersion,
} from "@/lib/sites";
import { versionChangeSummary } from "@/lib/versions";

export default function SiteHistoryPage() {
  const history = useVersionHistory<Site, SiteVersion>({
    recordPath: sitePath,
    versionsPath: siteVersionsPath,
  });
  if (history.status !== "ready") return <VersionGate state={history} />;
  const { record: site, walk } = history;
  const record = siteVersioned(site);

  return (
    <PageShell back title="Version history" subtitle={site.name}>
      <VersionHistory walk={walk}>
        {siteVersions(site, walk.items, walk.hasMore).map((version) => (
          <VersionRow
            key={version.number}
            record={record}
            version={version}
            summary={versionChangeSummary(version, { 1: "Published" })}
          />
        ))}
      </VersionHistory>
    </PageShell>
  );
}
