"use client";

import { useParams } from "next/navigation";

import type { EventDetail } from "@/types";
import { useApiResource } from "@/hooks/useApiResource";
import { PageError, PageLoading } from "@/components/ui/PageShell";
import { EventByline } from "@/components/event/EventByline";
import { eventLocation, eventPageSlots } from "@/components/event/EventDetailBody";
import { EventShell } from "@/components/event/EventShell";
import { StatusBadge } from "@/components/event/StatusBadge";
import { useEventActions } from "@/components/event/useEventActions";
import { RecordSubtitle } from "@/components/records/RecordBadges";

export default function EventPage() {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";
  const { data: geo, error, refetch } = useApiResource<EventDetail>(id ? `/events/${id}` : null);
  // Called before the early returns.
  const { panels, actions, sites } = useEventActions({ event: geo, onChanged: refetch });

  if (error) return <PageError error={error} onRetry={refetch} />;
  if (!geo) return <PageLoading />;

  return (
    <EventShell
      title={geo.title}
      byline={
        <RecordSubtitle
          byline={<EventByline event={geo} onCreditChanged={refetch} />}
          kind="event"
          badges={geo.status !== "geolocated" ? <StatusBadge status={geo.status} /> : null}
        />
      }
      actions={actions}
      panels={panels}
      body={{ ...eventPageSlots(geo, eventLocation(geo)), sites }}
    />
  );
}
