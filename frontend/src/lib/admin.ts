import { apiFetch } from "./api";
import type { components } from "./api-types";
import { withCursor } from "./pagination";
import type { ContentReport } from "./reports";

/** One onboarding invite row. ``x_handle`` is the handle the code binds;
 *  redemption copies it onto the new account as its bot-attribution link.
 *  ``sponsor`` is the analyst who minted it from Settings, null for an admin-minted code. */
export type InviteCode = components["schemas"]["AdminInviteCodeRead"];

type CreateInviteCodeBody = components["schemas"]["AdminInviteCodeCreate"];

/** `GET /admin/invite-codes` for one page; a path because the console reads it through
 *  `useCursorList`. */
export function inviteCodesPath(cursor: string | null): string {
  return withCursor("/admin/invite-codes", cursor);
}

export function createInviteCode(
  body: CreateInviteCodeBody
): Promise<InviteCode> {
  return apiFetch<InviteCode>("/admin/invite-codes", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Retire a code, keeping its row: the table still lists it as `revoked`. */
export function revokeInviteCode(id: string): Promise<InviteCode> {
  return apiFetch<InviteCode>(`/admin/invite-codes/${id}/revoke`, {
    method: "POST",
  });
}

/** Drop the row of a code no account was created from. A redeemed code is
 *  refused with a 409: its row is the account's origin record. */
export function deleteInviteCode(id: string): Promise<void> {
  return apiFetch<void>(`/admin/invite-codes/${id}`, { method: "DELETE" });
}

/** One row of the admin user search. ``email`` is NULL on legacy
 *  credential-less rows; ``x_handle`` is the handle the bot attributes mentions
 *  to (admin-linked, null when none is); ``sponsor`` minted the code the account
 *  was created from. */
export type AdminUser = components["schemas"]["AdminUserRead"];

export function searchUsers(query: string): Promise<AdminUser[]> {
  if (!query.trim()) return Promise.resolve([]);
  return apiFetch<AdminUser[]>(
    `/admin/users?q=${encodeURIComponent(query.trim())}`
  );
}

/** `PATCH /admin/users/{id}`: link or clear the X handle, or turn invite minting from Settings
 *  on or off. An omitted field keeps its value. */
export function updateUser(
  userId: string,
  body: components["schemas"]["AdminUserUpdate"]
): Promise<AdminUser> {
  return apiFetch<AdminUser>(`/admin/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** `media_count` is every stored file the hard delete freed; `sources` says what became of each
 *  source the event cited. */
export type AdminEventDeleteResponse =
  components["schemas"]["AdminEventDeleteResponse"];

/** `keepSources` keeps the sources nothing else cites as standalone sources of their owner. */
export function deleteEvent(
  id: string,
  options: { hard: boolean; keepSources?: boolean }
): Promise<AdminEventDeleteResponse> {
  const query = options.hard ? `?hard=true${options.keepSources ? "&keep_sources=true" : ""}` : "";
  return apiFetch<AdminEventDeleteResponse>(`/admin/events/${id}${query}`, { method: "DELETE" });
}

/** `media_count` is every file swept, source and proof roles alike. */
export type AdminUserDeleteResponse =
  components["schemas"]["AdminUserDeleteResponse"];

export function deleteUser(
  id: string,
  options: { hard: boolean }
): Promise<AdminUserDeleteResponse> {
  const path = `/admin/users/${id}${options.hard ? "?hard=true" : ""}`;
  return apiFetch<AdminUserDeleteResponse>(path, { method: "DELETE" });
}

export type AdminUserRestoreResponse =
  components["schemas"]["AdminUserRestoreResponse"];

/** Undo a soft delete: the account and the events its soft delete hid come back. */
export function restoreUser(id: string): Promise<AdminUserRestoreResponse> {
  return apiFetch<AdminUserRestoreResponse>(`/admin/users/${id}/restore`, {
    method: "POST",
  });
}

export type AdminPurgeDetectedResponse =
  components["schemas"]["AdminPurgeDetectedResponse"];

/** Hard-delete every detection the user owns, keeping the account.
 *  The broken-archive repair. */
export function purgeDetectedEvents(
  id: string
): Promise<AdminPurgeDetectedResponse> {
  return apiFetch<AdminPurgeDetectedResponse>(
    `/admin/users/${id}/detected-events`,
    { method: "DELETE" }
  );
}

/** One page of the report queue: open first, newest first. Offset-paged since the
 *  open/resolved flag isn't a keyset column. */
export type ContentReportList = components["schemas"]["ContentReportList"];

/** The three verdicts that close a report. A report is resolved once: a second
 *  verdict is a 409. */
export type ContentReportResolution =
  components["schemas"]["ContentReportUpdate"]["resolution"];

export function reportsPath(page: number, perPage: number): string {
  return `/admin/reports?page=${page}&per_page=${perPage}`;
}

export function resolveReport(
  reportId: string,
  resolution: ContentReportResolution
): Promise<ContentReport> {
  return apiFetch<ContentReport>(
    `/admin/reports/${reportId}/resolve`,
    { method: "POST", body: JSON.stringify({ resolution }) }
  );
}

/** Moderation state after the PATCH; `hidden_at` also says when the takedown landed. */
export type AdminEventModeration =
  components["schemas"]["AdminEventModerationRead"];

/** Move either moderation axis directly, with no report behind it, and the one
 *  verb that undoes a takedown. Omitting an axis leaves it exactly as it is. */
export function setEventModeration(
  id: string,
  body: components["schemas"]["AdminEventModerationUpdate"]
): Promise<AdminEventModeration> {
  return apiFetch<AdminEventModeration>(`/admin/events/${id}/moderation`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Machine-extraction quality signal (admin-only). Definitions live on the
 *  backend `AdminDetectionStatsRead` schema. */
export type DetectionStats = components["schemas"]["AdminDetectionStatsRead"];

/** The first UUID in `text`: a pasted ID alone or inside a link (`/events/{id}/v2`). */
export function idIn(text: string): string | null {
  return text.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i)?.[0].toLowerCase() ?? null;
}

/** A filed version after the redaction: `redacted` is true and the snapshot is empty. */
export type AdminRedactedVersion = components["schemas"]["EventVersionRead"];

/** Blank one filed version of an event, keeping its number. Idempotent. */
export function redactEventVersion(id: string, versionNo: number): Promise<AdminRedactedVersion> {
  return apiFetch<AdminRedactedVersion>(`/admin/events/${id}/versions/${versionNo}/redact`, {
    method: "POST",
  });
}

/** A case's takedown state after the PATCH: `hidden_at` is null once restored. */
export type AdminCaseModeration = components["schemas"]["AdminCaseHideResponse"];

/** The takedown state of each kind of record after the PATCH: `hidden_at` is null once
 *  restored. */
interface TakedownReads {
  case: AdminCaseModeration;
  site: components["schemas"]["AdminSiteModerationRead"];
  source: components["schemas"]["AdminSourceModerationRead"];
}

export type TakedownKind = keyof TakedownReads;

/** Withhold a case, a site or a source from every read but an admin's, or restore it. */
export function setTakedown<K extends TakedownKind>(
  kind: K,
  id: string,
  hidden: boolean
): Promise<TakedownReads[K]> {
  return apiFetch<TakedownReads[K]>(`/admin/${kind}s/${encodeURIComponent(id)}/moderation`, {
    method: "PATCH",
    body: JSON.stringify({ hidden }),
  });
}

/** The maintenance jobs, each `POST /admin/maintenance/{job}`. */
export type MaintenanceJob = "send-completion-digests";

/** The counts one job returns; a job fills only its own keys. */
export type AdminMaintenanceResult = components["schemas"]["AdminMaintenanceResponse"];

export function runMaintenance(job: MaintenanceJob): Promise<AdminMaintenanceResult> {
  return apiFetch<AdminMaintenanceResult>(`/admin/maintenance/${job}`, { method: "POST" });
}
