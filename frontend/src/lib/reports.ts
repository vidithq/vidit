import { apiFetch } from "./api";
import type { components } from "./api-types";

/** Report buckets, aliased from the generated spec so a backend rename fails `tsc`. */
export type ContentReportReason =
  components["schemas"]["ContentReportCreate"]["reason"];

/** One report as the admin queue reads it (`resolved_at === null` means open). */
export type ContentReport = components["schemas"]["ContentReportRead"];

export {
  REPORT_CONTACT_RETENTION_DAYS,
  REPORT_DETAILS_MAX_LEN,
  REPORT_DETAILS_MIN_LEN,
  REPORT_EMAIL_MAX_LEN,
  REPORT_NAME_MAX_LEN,
  REPORT_NAME_MIN_LEN,
  REPORT_RESOLUTION_NOTE_MAX_LEN,
} from "./api-constants";

/** Whether ``reason`` is a takedown request that requires DSA notice details
 *  (substantiated explanation, contact details unless CSAM-anonymous, and good-faith declaration). */
export const isTakedownReason = (reason: ContentReportReason | null): boolean =>
  reason !== null && reason !== "graphic_not_flagged";

/** One label per report bucket, shared by the report form and the admin queue. Keyed by the
 *  generated union so a new backend reason fails `tsc`. */
export const REPORT_REASON_LABELS: Record<ContentReportReason, string> = {
  illegal_content: "Illegal content",
  graphic_not_flagged: "Graphic content, not flagged",
  copyright: "Copyright",
  privacy: "Privacy",
  other: "Something else",
};

type ContentReportCreate = components["schemas"]["ContentReportCreate"];

/** What a report is filed against. */
export type ReportTargetKind = ContentReportCreate["kind"];

/** A record kind as prose names it: `assist_run` reads "assist run". */
export const kindNoun = (kind: string): string => kind.replace(/_/g, " ");

type ReportContentBody = Omit<
  ContentReportCreate,
  "kind" | "target_id" | "good_faith_confirmed" | "anonymous_csam"
> &
  Partial<Pick<ContentReportCreate, "good_faith_confirmed" | "anonymous_csam">>;

/** `POST /reports`. Open to anyone: `apiFetch` omits the CSRF header with no session cookie.
 *  The backend caps it per IP. */
export function reportContent(
  kind: ReportTargetKind,
  id: string,
  body: ReportContentBody,
): Promise<ContentReport> {
  return apiFetch<ContentReport>("/reports", {
    method: "POST",
    body: JSON.stringify({ kind, target_id: id, ...body }),
  });
}
