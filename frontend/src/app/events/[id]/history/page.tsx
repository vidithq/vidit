"use client";

import type { EventDetail, EventVersion } from "@/types";
import { useVersionHistory } from "@/hooks/useVersionPage";
import { EVENT_STATUS_META, VERSION_ZERO_META } from "@/lib/eventMeta";
import {
  eventVersioned,
  eventVersions,
  eventVersionsPath,
} from "@/lib/events";
import { versionChangeSummary } from "@/lib/versions";
import { VersionGate } from "@/components/records/VersionGate";
import { VersionHistory } from "@/components/records/VersionHistory";
import { VersionRow } from "@/components/records/VersionRow";
import { PageShell } from "@/components/ui/PageShell";

export default function EventHistoryPage() {
  const history = useVersionHistory<EventDetail, EventVersion>({
    recordPath: (id) => `/events/${id}`,
    versionsPath: eventVersionsPath,
  });
  if (history.status !== "ready") return <VersionGate state={history} />;
  const { record: geo, walk } = history;
  const record = eventVersioned(geo);
  const initialLabels: Record<number, string> = { 1: "Published" };
  if (geo.version_zero) {
    initialLabels[0] = EVENT_STATUS_META[VERSION_ZERO_META[geo.version_zero].status].label;
  }

  return (
    <PageShell back title="Version history" subtitle={geo.title}>
      <VersionHistory walk={walk}>
        {eventVersions(geo, walk.items, walk.hasMore).map((version) => (
          <VersionRow
            key={version.number}
            record={record}
            version={version}
            summary={versionChangeSummary(version, initialLabels)}
          />
        ))}
      </VersionHistory>
    </PageShell>
  );
}
