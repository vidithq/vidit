import { apiFetch } from "./api";
import type { components } from "./api-types";
import { changedFields, snapshotToEventView } from "./events";
import type { EventDetail, EventVersion } from "@/types";

export type Approval = components["schemas"]["ApprovalRead"];
export type ApprovalList = components["schemas"]["ApprovalList"];

/** The reviews of one version of an event; the live version when `versionNo` is omitted. */
export function approvalsPath(eventId: string, versionNo?: number): string {
  const base = `/events/${eventId}/approvals`;
  return versionNo === undefined ? base : `${base}?version_no=${versionNo}`;
}

/** The reviews of every version of an event, by version then oldest first. */
export function allApprovalsPath(eventId: string): string {
  return `${approvalsPath(eventId)}?all_versions=true`;
}

/** The latest version below `liveVersion` that one of `rows` approved, or null. */
export function approvalBefore(rows: Approval[], liveVersion: number): number | null {
  const versions = rows.filter((a) => a.version_no < liveVersion).map((a) => a.version_no);
  return versions.length > 0 ? Math.max(...versions) : null;
}

/** The versioned fields that differ between the filed version a reviewer approved and the live
 *  event, through the version pages' own `changedFields`. Null for a redacted version, whose
 *  content can no longer be compared. */
export function changesSince(current: EventDetail, approved: EventVersion): string[] | null {
  if (approved.redacted) return null;
  return changedFields(current, snapshotToEventView(current, approved));
}

/** Approve `versionNo`, the version the reader has on screen; the backend answers 409 when the
 *  live version moved on since. */
export function approveEvent(eventId: string, versionNo: number): Promise<Approval> {
  return apiFetch<Approval>(approvalsPath(eventId), {
    method: "POST",
    body: JSON.stringify({ version_no: versionNo }),
  });
}

/** Delete one approval as a site admin (`DELETE /admin/approvals/{id}`); its reviewer can approve
 *  that version again. */
export function deleteApproval(approvalId: string): Promise<void> {
  return apiFetch<void>(`/admin/approvals/${approvalId}`, { method: "DELETE" });
}

/** Whether the reader may approve the live version. False when `viewer_can_approve` is false or
 *  they already approved it. */
export function canApproveLive(
  event: { version_no: number },
  approvals: ApprovalList,
  userId: string | undefined,
): boolean {
  if (!approvals.viewer_can_approve || !userId) return false;
  return !approvals.items.some(
    (a) => a.version_no === event.version_no && a.reviewer.id === userId,
  );
}
