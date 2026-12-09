"use client";

import { useParams } from "next/navigation";
import Link from "next/link";

import { EventEditForm } from "@/components/event-form/edit/EventEditForm";
import { PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import type { EventDetail } from "@/types";
import { draftsHref, eventHref } from "@/lib/routes";

/**
 * The edit of one event, `EventEditForm` in both shapes: publishing a detection
 * or correcting a published geolocation. Both are owner-only; a `closed` row
 * has no edit.
 */
export default function EditEventPage() {
  const params = useParams();
  const { user, loading: authLoading } = useRequireAuth();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: geo, error, refetch } = useApiResource<EventDetail>(
    user && id ? `/events/${id}` : null
  );

  if (authLoading || !user) {
    return <PageLoading />;
  }

  if (error) {
    return <PageError error={error} onRetry={refetch} backHref="/map" />;
  }

  if (!geo) {
    return <PageLoading />;
  }

  const isOwner = user.id === geo.owner.id;

  // Writes are owner-only (403) and state-gated (409); refuse before the form.
  if (!isOwner) {
    return (
      <PageShell back title="Edit event">
        <p className="text-sm text-neutral-400">
          You can only edit your own events.{" "}
          <Link href={eventHref(geo.id)} className={TEXT_LINK}>
            View this event
          </Link>
          .
        </p>
      </PageShell>
    );
  }

  // What is left is `closed`, which no write reopens.
  if (geo.status !== "detected" && geo.status !== "geolocated") {
    return (
      <PageShell back title="Edit event">
        <p className="text-sm text-neutral-400">
          This event is {geo.status}, so it has no edit form.{" "}
          <Link
            href={eventHref(geo.id)}
            className={TEXT_LINK}
          >
            View it
          </Link>
          .
        </p>
      </PageShell>
    );
  }

  // Return to the queue after a publish, the event after a version.
  const doneHref =
    geo.status === "geolocated"
      ? eventHref(geo.id)
      : draftsHref(user.username);

  return (
    <EventEditForm
      geo={geo}
      redirectTo={doneHref}
      onCreditChanged={refetch}
    />
  );
}
