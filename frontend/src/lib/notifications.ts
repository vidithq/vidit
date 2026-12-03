import { apiFetch } from "./api";
import type { components } from "./api-types";
import { formatDate } from "./format";
import { organizationPath } from "./organizations";
import { withCursor } from "./pagination";
import { eventHref, profileHref, sourceHref } from "./routes";
import { MAX_PAGE_SIZE, NOTIFICATION_KIND_LABELS } from "./api-constants";

export type Notification = components["schemas"]["NotificationRead"];
export type NotificationKind = Notification["kind"];
export type UnreadCount = components["schemas"]["NotificationUnreadCount"];

const NOTIFICATIONS_PATH = "/notifications";
export const UNREAD_COUNT_PATH = "/notifications/unread-count";

export function notificationsPath(cursor: string | null): string {
  return withCursor(NOTIFICATIONS_PATH, cursor);
}

/** Mark the rows the feed displayed read, in requests of at most `MAX_PAGE_SIZE` ids, the
 *  most one `POST /notifications/read` takes. */
export async function markNotificationsRead(ids: string[]): Promise<void> {
  for (let i = 0; i < ids.length; i += MAX_PAGE_SIZE) {
    await apiFetch<void>(`${NOTIFICATIONS_PATH}/read`, {
      method: "POST",
      body: JSON.stringify({ ids: ids.slice(i, i + MAX_PAGE_SIZE) }),
    });
  }
}

/** Dismiss one of your notifications: it leaves your list. */
export function dismissNotification(id: string): Promise<void> {
  return apiFetch<void>(`${NOTIFICATIONS_PATH}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Per-kind copy for the feed and the settings rows. Keyed by the generated kind, so a kind
 *  the backend registers fails the type-check until it gets its wording here. Labels come from
 *  `NOTIFICATION_KIND_LABELS` generated from the backend. */
export const NOTIFICATION_KIND_COPY: Record<
  NotificationKind,
  { label: string; setting: string }
> = {
  request_fulfilled: {
    label: NOTIFICATION_KIND_LABELS.request_fulfilled,
    setting: "Someone geolocates a request you opened.",
  },
  new_follower: {
    label: NOTIFICATION_KIND_LABELS.new_follower,
    setting: "Someone follows you.",
  },
  co_geolocator_invite: {
    label: NOTIFICATION_KIND_LABELS.co_geolocator_invite,
    setting: "Someone invites you to share the credit of their geolocation.",
  },
  co_geolocator_removed: {
    label: NOTIFICATION_KIND_LABELS.co_geolocator_removed,
    setting: "The owner of a geolocation removes you from its geolocators.",
  },
  ownership_transferred: {
    label: NOTIFICATION_KIND_LABELS.ownership_transferred,
    setting: "A geolocation you share passes to you because its owner's account was removed.",
  },
  organization_invite: {
    label: NOTIFICATION_KIND_LABELS.organization_invite,
    setting: "An org manager invites you to join an organization.",
  },
  organization_invite_accepted: {
    label: NOTIFICATION_KIND_LABELS.organization_invite_accepted,
    setting: "Someone accepts your invite to an organization.",
  },
  organization_manager_inherited: {
    label: NOTIFICATION_KIND_LABELS.organization_manager_inherited,
    setting: "You become an org manager because the last one left Vidit.",
  },
  re_approve_requested: {
    label: NOTIFICATION_KIND_LABELS.re_approve_requested,
    setting: "A geolocation you, or an organization you manage, approved gets a new version.",
  },
  approval_received: {
    label: NOTIFICATION_KIND_LABELS.approval_received,
    setting: "Someone approves your geolocation, as themselves or for an organization.",
  },
  approval_request_received: {
    label: NOTIFICATION_KIND_LABELS.approval_request_received,
    setting: "Someone asks you, or an organization you manage, to approve their geolocation.",
  },
  approval_request_declined: {
    label: NOTIFICATION_KIND_LABELS.approval_request_declined,
    setting: "An analyst or an organization you asked declines to approve your geolocation.",
  },
  organization_approval_removed: {
    label: NOTIFICATION_KIND_LABELS.organization_approval_removed,
    setting: "An organization that approved your geolocation is removed from Vidit.",
  },
  source_version_published: {
    label: NOTIFICATION_KIND_LABELS.source_version_published,
    setting: "Someone publishes a new version of a source your published geolocations cite.",
  },
};

const REQUEST_OUTCOME_LABEL: Record<NonNullable<Notification["approval_request_status"]>, string> =
  {
    approved: "Approved",
    declined: "Declined",
  };

/** The feed row's label: the kind, the date, and how an answered approval request ended. */
export function notificationLabel(n: Notification): string {
  const parts = [NOTIFICATION_KIND_COPY[n.kind].label, formatDate(n.created_at)];
  if (n.approval_request_status) parts.push(REQUEST_OUTCOME_LABEL[n.approval_request_status]);
  return parts.join(" · ");
}

/** The feed row's sentence and destination. */
// The kinds where an organization, not the member on the row, is the one acting: its approval
// landed, or it declined a request.
const ORGANIZATION_ACTS: ReadonlySet<NotificationKind> = new Set([
  "approval_received",
  "approval_request_declined",
]);

/** The picture of who is behind a row: the organization's logo where the organization acts, else
 *  the actor's picture. Null when the row has no actor (a system kind, an erased account), so the
 *  feed falls back to the kind's icon. */
export function notificationAvatar(
  n: Notification,
): { name: string; avatarUrl: string | null; shape: "circle" | "square" } | null {
  if (n.organization && ORGANIZATION_ACTS.has(n.kind)) {
    return { name: n.organization.name, avatarUrl: n.organization.avatar_url ?? null, shape: "square" };
  }
  if (n.actor) {
    return { name: n.actor.username, avatarUrl: n.actor.avatar_url ?? null, shape: "circle" };
  }
  return null;
}

export function describeNotification(n: Notification): { text: string; href: string } {
  const actor = n.actor?.username ?? "Someone";
  const title = n.event?.title ?? "";
  const toEvent = n.event ? eventHref(n.event.id) : "/notifications";
  const organization = n.organization?.name ?? "an organization";
  switch (n.kind) {
    case "request_fulfilled":
      return {
        text: `${actor} geolocated your request: ${title}`,
        href: n.event ? eventHref(n.event.id) : "/requests",
      };
    case "new_follower":
      return {
        text: `${actor} followed you`,
        href: n.actor ? profileHref(n.actor.username) : "/notifications",
      };
    case "co_geolocator_invite":
      return {
        text: `${actor} invited you to share the credit of: ${title}`,
        href: toEvent,
      };
    case "co_geolocator_removed":
      return {
        text: `${actor} removed you from the geolocators of: ${title}`,
        href: toEvent,
      };
    case "ownership_transferred":
      return {
        text: `You now own: ${title}. Its previous owner's account was removed.`,
        href: toEvent,
      };
    case "organization_invite":
      return {
        text: `${actor} invited you to join ${organization}`,
        href: n.organization ? organizationPath(n.organization.slug) : "/notifications",
      };
    case "organization_invite_accepted":
      return {
        text: `${actor} joined ${organization}`,
        href: n.organization ? organizationPath(n.organization.slug) : "/notifications",
      };
    case "organization_manager_inherited":
      return {
        text: `You are now an org manager of ${organization}`,
        href: n.organization ? organizationPath(n.organization.slug) : "/notifications",
      };
    // The four kinds below name an organization when the approval or the request is one.
    case "re_approve_requested":
      return {
        text: `${actor} published a new version of a geolocation ${n.organization ? organization : "you"} approved: ${title}`,
        href: toEvent,
      };
    case "approval_received":
      return {
        text: `${actor} approved your geolocation${n.organization ? ` for ${organization}` : ""}: ${title}`,
        href: toEvent,
      };
    case "approval_request_received":
      return {
        text: `${actor} asked ${n.organization ? organization : "you"} to approve: ${title}`,
        href: toEvent,
      };
    case "approval_request_declined":
      return {
        text: `${actor} declined${n.organization ? ` for ${organization}` : ""} to approve: ${title}`,
        href: toEvent,
      };
    case "organization_approval_removed":
      return {
        text: `${n.organization_name ?? "An organization"} was removed from Vidit; its approval of ${title} is gone`,
        href: toEvent,
      };
    case "source_version_published":
      return {
        text: `${actor} published ${n.source ? `version ${n.source.version_no}` : "a new version"} of a source you cite${n.source?.title ? `: ${n.source.title}` : ""}`,
        href: n.source ? sourceHref(n.source.id) : "/notifications",
      };
  }
}

/** Turn off one kind of notification email, named by the signed token of its unsubscribe link.
 *  Works without a session. */
export function unsubscribeFromNotificationEmail(token: string): Promise<void> {
  return apiFetch<void>(`${NOTIFICATIONS_PATH}/unsubscribe?token=${encodeURIComponent(token)}`, {
    method: "POST",
  });
}

/** The kind a notification unsubscribe token names (`<user>.<kind>.<signature>`), or null. */
export function unsubscribeTokenKind(token: string): NotificationKind | null {
  const kind = token.split(".")[1];
  return kind && Object.hasOwn(NOTIFICATION_KIND_COPY, kind) ? (kind as NotificationKind) : null;
}
