"use client";

import { CAPTURE_DEVICE_LABELS, type CaptureDevice } from "@/lib/sources";
import { Bot, Camera, MapPin, Swords } from "lucide-react";

import { profileSearchHref } from "@/lib/search";
import { userPath, type UserStats } from "@/lib/users";
import { useApiResource } from "@/hooks/useApiResource";
import { ActivityHeatmap } from "@/components/ui/ActivityHeatmap";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceHostBar } from "@/components/ui/SourceHostBar";
import { StatGrid, StatTile } from "@/components/ui/StatTile";

/**
 * The shape-of-work section on the public profile: two live-status counts and the leading conflict
 * and source kind as four tiles, the source-origin bar, and the month grid, all from
 * `GET /users/{username}/stats`. Renders nothing until stats arrive, for a profile with no events,
 * or after a failed fetch (it never blocks the profile).
 *
 * The only home for the work figures: the identity line carries social and account metadata. Each
 * tile names its figure once; the ranked lists behind the leaders aren't printed.
 *
 * Every tile links into `/search` scoped to this analyst via `profileSearchHref`, so a reader can
 * check a figure on the events it was summed off. A tile with no value (`None`) carries no link.
 *
 * One population feeds every block: the live `geolocated` and `detected` events, detections
 * included. Charts on published work beside tiles counting detections would print two answers
 * with nothing to explain the gap. No block carries a helper line: a heading's `?` holds its
 * definition.
 */
export function ProfileInsights({ username }: { username: string }) {
  // A failed read leaves `data` null and is deliberately not shown: see the component doc.
  const { data: stats } = useApiResource<UserStats>(`${userPath(username)}/stats`);

  if (!stats || stats.total_events === 0) {
    return null;
  }

  // The head of each ranked list (ordered count desc then name server-side), all the card prints.
  const topConflict = stats.top_conflicts[0];
  const topDevice = stats.capture_devices[0];

  return (
    <Card as="section">
      <SectionEyebrow title="Insights" margin="none" />

      <StatGrid>
        <StatTile
          icon={MapPin}
          label="Geolocated"
          value={stats.geolocated_count}
          href={profileSearchHref(username, { show: ["geolocated"] })}
        />
        {/* Bot, the one detected marker across the app (StatusBadge, DetectionsEntry). */}
        <StatTile
          icon={Bot}
          label="Detected"
          value={stats.detected_count}
          href={profileSearchHref(username, { show: ["detected"] })}
        />
        {/* `small`: a conflict name is a title ("Russo-Ukrainian War"), and the tile must hold it at 375 px. */}
        <StatTile
          icon={Swords}
          label="Top conflict"
          small
          value={topConflict ? topConflict.name : "None"}
          href={
            topConflict
              ? profileSearchHref(username, { conflicts: [topConflict.name] })
              : undefined
          }
        />
        <StatTile
          icon={Camera}
          label="Top capture device"
          small
          value={
            topDevice
              ? (CAPTURE_DEVICE_LABELS[topDevice.name as CaptureDevice] ?? topDevice.name)
              : "None"
          }
          href={
            topDevice
              ? profileSearchHref(username, { captureDevices: [topDevice.name] })
              : undefined
          }
        />
      </StatGrid>

      {/* From `lg` up the two charts share a row, so the month cells, which are square, stay small
          on the wide column. */}
      <div className="grid gap-4 lg:grid-cols-2 lg:gap-6">
        {/* Where the footage came from: the beat an analyst works reads off the hosts. The `?` is the
            source links definition, not to be confused with the source kind above. */}
        <div>
          <SectionEyebrow title="Source origin" concept="source_links" as="h3" margin="sm" />
          <SourceHostBar
            hosts={stats.source_hosts}
            otherCount={stats.other_hosts_count}
            noSourceCount={stats.no_source_count}
          />
        </div>

        {/* The axis is the date the event happened, not when it was posted or imported. The heading is
            the name the field carries on the submit and edit forms; its `?` settles the ambiguity. */}
        <div>
          <SectionEyebrow title="Event dates" concept="occurred_date" as="h3" margin="sm" />
          <ActivityHeatmap buckets={stats.activity} />
        </div>
      </div>
    </Card>
  );
}
