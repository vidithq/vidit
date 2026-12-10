"use client";

import type { EventDetail, EventVersion } from "@/types";
import { useFiledVersion } from "@/hooks/useVersionPage";
import { VERSION_ZERO_META } from "@/lib/eventMeta";
import {
  eventVersion,
  eventVersionPath,
  eventVersioned,
  versionLabel,
} from "@/lib/events";
import { VersionApprovals } from "@/components/event/Approvals";
import { eventLocation, eventPageSlots } from "@/components/event/EventDetailBody";
import { EventByline } from "@/components/event/EventReadPage";
import { EventShell } from "@/components/event/EventShell";
import { StatusBadge } from "@/components/event/StatusBadge";
import { RecordSubtitle } from "@/components/records/RecordBadges";
import { VersionBanner } from "@/components/records/VersionBanner";
import { VersionGate } from "@/components/records/VersionGate";
import { VersionSelector } from "@/components/records/VersionSelector";
import { EmptyState } from "@/components/ui/EmptyState";
import { eventHref } from "@/lib/routes";

export default function EventVersionPage() {
  const filed = useFiledVersion<EventDetail, EventVersion>({
    recordPath: (id) => `/events/${id}`,
    versionPath: eventVersionPath,
    versioned: eventVersioned,
    href: eventHref,
  });
  if (filed.status !== "ready") return <VersionGate state={filed} />;
  const { record: geo, versioned, number, row, producedBy } = filed;

  const version = eventVersion(geo, number, { own: row, producedBy });
  const zero = number === 0;
  const verb =
    zero && geo.version_zero
      ? VERSION_ZERO_META[geo.version_zero].verb
      : number === 1
        ? "published"
        : "edited";

  const versionStatus = version.view?.status ?? (zero ? "draft" : geo.status);

  return (
    <EventShell
      title={version.view?.title ?? geo.title}
      byline={
        <RecordSubtitle
          byline={
            <EventByline
              event={zero && version.editor ? { owner: version.editor, geolocators: [] } : geo}
            />
          }
          kind="event"
          badges={versionStatus !== "geolocated" ? <StatusBadge status={versionStatus} /> : null}
        />
      }
      actions={{
        pinned: <VersionSelector record={versioned} selected={number} />,
        below: number > 0 ? <VersionApprovals event={geo} versionNo={number} /> : null,
      }}
      panels={
        <>
          <VersionBanner
            record={versioned}
            version={version}
            verb={verb}
            lead={zero ? `The ${versionLabel(geo, 0).toLowerCase()} this event was published from` : undefined}
          />
          {!version.view && (
            <EmptyState>
              An administrator redacted this version, so its content is no longer
              served. The version keeps its number and its place in the history.
            </EmptyState>
          )}
        </>
      }
      body={version.view ? eventPageSlots(version.view, eventLocation(version.view)) : undefined}
    />
  );
}
