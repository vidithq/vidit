import { apiFetch } from "./api";
import type { components } from "./api-types";
import { APPROVAL_REQUEST_AUDIENCE_DEFAULT } from "./api-constants";

export type ApprovalRequest = components["schemas"]["ApprovalRequestRead"];
export type ApprovalRequestTargets = components["schemas"]["ApprovalRequestTargetList"];
export type ApprovalRequestAudience =
  components["schemas"]["UserPreferencesRead"]["approval_request_audience"];

/** Whom an approval request asks: an analyst by username. */
export type ApprovalRequestTarget = { username: string };

/** The audience of an analyst who never chose one. */
export { APPROVAL_REQUEST_AUDIENCE_DEFAULT };

// Keyed by the generated audience values, so a value the backend adds fails the type-check.
const AUDIENCE_LABELS: Record<ApprovalRequestAudience, string> = {
  following: "People I follow",
  everyone: "Everyone",
  nobody: "Nobody",
};

function audienceOptions(labels: Record<ApprovalRequestAudience, string>) {
  return (Object.keys(labels) as ApprovalRequestAudience[]).map((value) => ({
    value,
    label: labels[value],
  }));
}

/** The Settings choices for who may send the reader an approval request. */
export const APPROVAL_REQUEST_AUDIENCE_OPTIONS = audienceOptions(AUDIENCE_LABELS);

/** Open requests on an event: every one for its geolocators, the reader's own otherwise. */
export function approvalRequestsPath(eventId: string): string {
  return `/events/${eventId}/approval-requests`;
}

/** The analysts the reader can ask to approve the event now, narrowed by a substring of the
 *  username. */
export function approvalRequestTargetsPath(eventId: string, query: string): string {
  return `/events/${eventId}/approval-request-targets?q=${encodeURIComponent(query)}`;
}

export function requestApproval(
  eventId: string,
  target: ApprovalRequestTarget,
): Promise<ApprovalRequest> {
  return apiFetch<ApprovalRequest>(approvalRequestsPath(eventId), {
    method: "POST",
    body: JSON.stringify(target),
  });
}

export function declineApprovalRequest(eventId: string, requestId: string): Promise<ApprovalRequest> {
  return apiFetch<ApprovalRequest>(`${approvalRequestsPath(eventId)}/${requestId}/decline`, {
    method: "POST",
  });
}
