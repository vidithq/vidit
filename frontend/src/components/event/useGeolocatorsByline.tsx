"use client";

import { useRef, useState, type ReactNode } from "react";
import { UserPlus } from "lucide-react";

import type { AuthorRef, EventDetail } from "@/types";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import {
  creditedAuthors,
  GEOLOCATOR_CAP_MESSAGE,
  geolocatorInvitesPath,
  inviteGeolocator,
  MAX_EVENT_GEOLOCATORS,
  removeGeolocator,
  withdrawGeolocatorInvite,
  type GeolocatorInvite,
} from "@/lib/geolocatorCredit";
import { profileHref } from "@/lib/routes";
import { suggestAuthors, type AnalystRef } from "@/lib/search";
import { ItemSearch } from "@/components/ui/ItemSearch";
import { analystItem } from "@/components/items";
import { AuthorByline, BYLINE_GAP } from "@/components/ui/AuthorByline";
import { cn } from "@/lib/cn";
import { AvatarStack, type AvatarStackItem } from "@/components/ui/AvatarStack";
import { Popover } from "@/components/ui/Popover";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

const ADD_LABEL = "Invite a geolocator";

/** Why `name` cannot join a credit line, or null. `credited` starts with the reader, who owns
 *  the event. The local copies of the server's `already_geolocator`, `already_invited` and
 *  `too_many_geolocators` refusals, so a pick that cannot land never leaves the picker. */
function inviteRefusal(name: string, credited: string[], invited: string[]): string | null {
  if (name === credited[0]) return "You are already a geolocator of this event.";
  if (credited.includes(name)) return "This analyst is already a geolocator of this event.";
  if (invited.includes(name)) return "This analyst is already invited.";
  if (credited.length + invited.length >= MAX_EVENT_GEOLOCATORS) return GEOLOCATOR_CAP_MESSAGE;
  return null;
}

function picture(
  person: AnalystRef,
  label: string,
  remove: AvatarStackItem["remove"],
  muted = false,
  link = true,
): AvatarStackItem {
  return {
    key: person.username,
    name: person.username,
    avatarUrl: person.avatar_url,
    label,
    href: link ? profileHref(person.username) : undefined,
    remove,
    muted,
  };
}

/** The byline on one line: the owner, each co-geolocator and pending invitee as a picture with its
 *  remove disc, then the add button. Nothing opens in the page, so nothing moves. The pictures
 *  take the page byline's 20px and the add button stays within that line, so the line keeps the
 *  page byline's height. */
function BylineRow({
  owner,
  pictures,
  add,
}: {
  owner: AuthorRef;
  pictures: AvatarStackItem[];
  add: ReactNode;
}) {
  return (
    <span className={cn("inline-flex flex-wrap items-center", BYLINE_GAP)}>
      <AuthorByline author={owner} avatar />
      {/* Every picture shows: the server caps the geolocators and invitations. */}
      <AvatarStack items={pictures} label="Co-geolocators" spacing="gap" size="sm" />
      {add}
    </span>
  );
}

/** The add button: a popover holding the account picker. A pick that `onAdd` accepts closes it;
 *  a refusal prints under the field and keeps it open. */
function AddGeolocator({
  onAdd,
  onClearError,
  error,
  note,
}: {
  onAdd: (analyst: AnalystRef) => boolean | Promise<boolean>;
  onClearError: () => void;
  error: string | null;
  note: string;
}) {
  // Picking settles ItemSearch's query to "" synchronously; ignore that reset so a refusal stays visible.
  const pickingRef = useRef(false);
  return (
    <Popover label={ADD_LABEL} icon={<UserPlus size={12} />} compact onClose={onClearError}>
      {(close) => {
        // A local pick closes at once; an invitation once it lands.
        const pick = (analyst: AnalystRef) => {
          pickingRef.current = true;
          const added = onAdd(analyst);
          if (added === true) close();
          else if (added instanceof Promise) void added.then((ok) => ok && close());
        };
        return (
          <>
            <ItemSearch
              aria-label={ADD_LABEL}
              search={suggestAuthors}
              minChars={2}
              toItem={analystItem}
              rowKey={(analyst) => analyst.username}
              onPick={pick}
              onSubmitText={(username) => pick({ username })}
              onQueryChange={() => {
                if (pickingRef.current) {
                  pickingRef.current = false;
                  return;
                }
                onClearError();
              }}
              placeholder="Username"
              emptyText="No analyst with a published geolocation matches. Press Enter to invite this exact username."
              autoFocus
            />
            <p className="px-1 text-xs text-neutral-500">{note}</p>
            {error && (
              <ErrorNotice error={error} />
            )}
          </>
        );
      }}
    </Popover>
  );
}

/** A published edit's byline, for the owner: the credited geolocators, the pending invitations
 *  faded, the add button. Each change applies on click through its own endpoint and never makes a
 *  version. Removing a co-geolocator takes their credit, so its trash confirms in place;
 *  withdrawing an invitation is undone by inviting again, so its cross acts at once. */
export function GeolocatorsByline({
  event,
  onChanged,
}: {
  event: EventDetail;
  onChanged: () => void;
}) {
  const invites = useApiResource<GeolocatorInvite[]>(geolocatorInvitesPath(event.id));
  const [refusal, setRefusal] = useState<string | null>(null);
  const send = useMutation(
    async (name: string) => {
      await inviteGeolocator(event.id, name);
      return true;
    },
    { fallback: "Failed to update the geolocators", onSuccess: () => invites.refetch() },
  );
  const change = useMutation(
    (kind: "remove" | "withdraw", name: string) =>
      kind === "remove" ? removeGeolocator(event.id, name) : withdrawGeolocatorInvite(event.id, name),
    {
      fallback: "Failed to update the geolocators",
      onSuccess: (_result, kind) => {
        invites.refetch();
        if (kind === "remove") onChanged();
      },
    },
  );
  const credited = creditedAuthors(event);
  const [, ...coGeolocators] = credited;
  const clearInviteError = () => {
    setRefusal(null);
    send.reset();
  };
  const invite = async (analyst: AnalystRef): Promise<boolean> => {
    const name = analyst.username;
    const refused = inviteRefusal(
      name,
      credited.map((person) => person.username),
      (invites.data ?? []).map(({ user }) => user.username),
    );
    setRefusal(refused);
    if (refused) return false;
    return (await send.run(name)) ?? false;
  };
  const pictures = [
    ...coGeolocators.map((person) =>
      picture(person, person.username, {
        label: `Remove ${person.username}`,
        onClick: () => void change.run("remove", person.username),
        confirms: true,
      }),
    ),
    ...(invites.data ?? []).map(({ user }) =>
      picture(
        user,
        `${user.username}, invitation pending`,
        {
          label: `Withdraw the invitation of ${user.username}`,
          onClick: () => void change.run("withdraw", user.username),
        },
        true,
      ),
    ),
  ];
  return (
    <>
      <BylineRow
        owner={event.owner}
        pictures={pictures}
        add={
          <AddGeolocator
            onAdd={invite}
            onClearError={clearInviteError}
            error={refusal ?? send.error}
            note={`They are credited once they accept. Editing and closing stay with you. ${GEOLOCATOR_CAP_MESSAGE}`}
          />
        }
      />
      {invites.error && (
        <ErrorNotice error={invites.error} onRetry={invites.refetch} className="mt-2" />
      )}
      {change.error && <ErrorNotice error={change.error} className="mt-2" />}
    </>
  );
}

/**
 * A form that publishes (the submit form or a draft's publish form): the
 * reader's byline, since the reader owns the event once it is published, and the co-geolocators
 * they pick, faded until the publish invites them. Nothing is sent from the byline: `invitees`
 * are the picked usernames, which only the publish posts.
 */
export function useDraftGeolocatorsByline(resetKey?: string): {
  byline: ReactNode;
  invitees: string[];
  /** The analysts picked so far, which the submit form's stored draft keeps. */
  picks: AnalystRef[];
  setPicks: (picks: AnalystRef[]) => void;
} {
  const { user } = useAuth();
  const [picked, setPicked] = useState<AnalystRef[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [lastKey, setLastKey] = useState(resetKey);
  if (resetKey !== lastKey) {
    setLastKey(resetKey);
    setPicked([]);
    setError(null);
  }
  const add = (analyst: AnalystRef) => {
    const name = analyst.username;
    // The reader owns the event once it is published, so they hold the first credit.
    const refused = inviteRefusal(name, user ? [user.username] : [], picked.map((p) => p.username));
    setError(refused);
    if (refused) return false;
    setPicked([...picked, analyst]);
    return true;
  };
  const pictures = picked.map((analyst) => {
    const name = analyst.username;
    return picture(
      analyst,
      `${name}, invited when you publish`,
      {
        label: `Remove ${name}`,
        onClick: () => setPicked(picked.filter((other) => other.username !== name)),
      },
      true,
      false,
    );
  });
  return {
    byline: user && (
      <BylineRow
        owner={user}
        pictures={pictures}
        add={
          <AddGeolocator
            onAdd={add}
            onClearError={() => setError(null)}
            error={error}
            note={`Invited when you publish the geolocation, credited once they accept. ${GEOLOCATOR_CAP_MESSAGE}`}
          />
        }
      />
    ),
    invitees: picked.map((p) => p.username),
    picks: picked,
    setPicks: setPicked,
  };
}
