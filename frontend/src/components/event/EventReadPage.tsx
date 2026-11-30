"use client";

import { useParams } from "next/navigation";
import { Users } from "lucide-react";

import type { EventDetail } from "@/types";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { cn } from "@/lib/cn";
import { creditedAuthors, creditProps, removeGeolocator } from "@/lib/geolocatorCredit";
import { AuthorByline, BYLINE_GAP } from "@/components/ui/AuthorByline";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageError, PageLoading } from "@/components/ui/PageShell";
import { Popover } from "@/components/ui/Popover";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { eventLocation, eventPageSlots } from "@/components/event/EventDetailBody";
import { EventShell } from "@/components/event/EventShell";
import { useEventActions, type ActionSurface } from "@/components/event/useEventActions";

/** One credited analyst. The reader's own row carries **Leave**, which takes their credit away,
 * so it confirms in place. */
function CreditRow({
  author,
  leave,
}: {
  author: { username: string; avatar_url?: string | null };
  leave?: { run: () => void; disabled: boolean };
}) {
  return (
    <div className="flex items-center justify-between gap-2 py-2">
      <AuthorByline author={author} avatar className="text-sm min-w-0" />
      {leave && (
        <ConfirmButton
          action="leave"
          label="Leave"
          onConfirm={leave.run}
          disabled={leave.disabled}
        />
      )}
    </div>
  );
}

/**
 * The geolocators of a published event, owner first, as a co-geolocator reads them, with
 * **Leave** on their own row. Credit grants no edit right, so nothing else here acts on the
 * event.
 */
function GeolocatorsPanel({
  event,
  username,
  onChanged,
}: {
  event: Pick<EventDetail, "id" | "owner" | "geolocators">;
  username: string;
  onChanged: () => void;
}) {
  const leave = useMutation((name: string) => removeGeolocator(event.id, name), {
    fallback: "Failed to update the geolocators",
    onSuccess: onChanged,
  });
  return (
    <div className="space-y-4">
      <div className="divide-y divide-neutral-800">
        {creditedAuthors(event).map((author) => (
          <CreditRow
            key={author.id}
            author={author}
            leave={
              author.username === username
                ? { run: () => void leave.run(author.username), disabled: leave.loading }
                : undefined
            }
          />
        ))}
      </div>
      {leave.error && <ErrorNotice error={leave.error} />}
    </div>
  );
}

/** An event's page byline, from the row: the owner, then every co-geolocator as a picture.
 *  An active co-geolocator on a live published event gets an inline **Geolocators** popover
 *  trigger to review credit or leave. */
export function EventByline({
  event,
  onCreditChanged,
}: {
  event: Pick<EventDetail, "owner" | "geolocators"> & Partial<Pick<EventDetail, "id" | "status">>;
  onCreditChanged?: () => void;
}) {
  const auth = useOptionalAuth();
  const user = auth?.user ?? null;
  // Mirrors backend geolocator_credit._require_published; change both.
  const canSeeCredit =
    onCreditChanged !== undefined &&
    event.id !== undefined &&
    event.status === "geolocated" &&
    user !== null &&
    user.id !== event.owner.id &&
    event.geolocators.some((g) => g.id === user.id);

  if (!canSeeCredit) {
    return <AuthorByline {...creditProps(event)} coAuthorsAs="avatars" avatar />;
  }

  const creditEvent = {
    id: event.id!,
    owner: event.owner,
    geolocators: event.geolocators,
  };

  return (
    <span className={cn("inline-flex flex-wrap items-center", BYLINE_GAP)}>
      <AuthorByline {...creditProps(event)} coAuthorsAs="avatars" avatar />
      <Popover key={`credit-${creditEvent.id}`} label="Geolocators" icon={<Users size={12} />} compact>
        {(close) => (
          <>
            <SectionEyebrow title="Geolocators" concept="geolocators" margin="none" />
            <GeolocatorsPanel
              event={creditEvent}
              username={user.username}
              onChanged={() => {
                onCreditChanged();
                close();
              }}
            />
          </>
        )}
      </Popover>
    </span>
  );
}

/**
 * The read page of one row at `/events/{id}` or `/requests/{id}`: `EventShell` filled from
 * `GET /events/{id}`, the actions of `useEventActions` for the surface, the body of
 * `eventPageSlots`. A request carries no Location module, since its coordinates are a guess, and
 * no Sites block.
 */
export function EventReadPage({ surface }: { surface: ActionSurface }) {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";
  const { data: geo, error, refetch } = useApiResource<EventDetail>(id ? `/events/${id}` : null);
  // Called before the early returns.
  const { panels, actions, sites } = useEventActions({ event: geo, surface, onChanged: refetch });

  if (error) return <PageError error={error} onRetry={refetch} />;
  if (!geo) return <PageLoading />;

  return (
    <EventShell
      title={geo.title}
      byline={
        <EventByline event={geo} onCreditChanged={surface === "event" ? refetch : undefined} />
      }
      actions={actions}
      panels={panels}
      body={
        surface === "event"
          ? { ...eventPageSlots(geo, eventLocation(geo)), sites }
          : eventPageSlots(geo, null)
      }
    />
  );
}
