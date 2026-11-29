import { API_URL, ApiError } from "./api";
import type { components } from "./api-types";
import { CSRF_HEADER, readCsrfToken } from "./auth";
import {
  NO_ANSWER,
  errorText,
  plainError,
  readResponse,
  type ErrorCode,
  type ReadableError,
} from "./errors";
import { appendEventFilterParams, type EventFilterParams } from "./search";
import { reportSessionRejected } from "./session";
import type { EventDetail } from "@/types";

export type OsaExportFormat = "json" | "zip";
export type OsaImportResult = components["schemas"]["OsaImportResult"];

export interface OsaValidationIssue {
  code: string;
  path: string;
  message: string;
}

export class OsaImportError extends ApiError {
  readonly issues: OsaValidationIssue[];

  constructor(
    message: string,
    status: number,
    code: ErrorCode | null,
    sessionRejected: boolean,
    readable: ReadableError,
    issues: OsaValidationIssue[],
  ) {
    super(message, status, code, sessionRejected, readable);
    this.name = "OsaImportError";
    this.issues = issues;
  }
}

export type OsaEventsExportParams = EventFilterParams & {
  q?: string;
  bbox?: string;
  ids?: string[];
  conflictIds?: string[];
};

const CODED_MESSAGES: Partial<Record<ErrorCode, string>> = {
  event_not_exportable:
    "This event cannot be exported to OSA without coordinates and at least one source.",
  source_not_exportable:
    "This source cannot be exported to OSA without at least one link or media file.",
  no_exportable_events: "No exportable events match the current view.",
  invalid_osa_archive: "That archive is not a valid OSA package.",
  invalid_osa_document: "The OSA document failed validation.",
  osa_archive_too_large: "That file exceeds the OSA import size limit.",
  unsupported_osa_media_type: "Upload an OSA JSON (.osa.json) or package (.osa.zip) file.",
  conflict_not_found: "The selected conflict was not found.",
};

function retryAfterSeconds(res: Response): number | null {
  const value = Number(res.headers.get("Retry-After"));
  return Number.isFinite(value) && value > 0 ? value : null;
}

function sanitizeFilename(raw: string): string | null {
  const cleaned = raw.trim().replace(/^["']|["']$/g, "");
  const base = cleaned.split(/[\\/]/).pop()?.trim() ?? "";
  return base || null;
}

export function parseContentDispositionFilename(header: string | null): string | null {
  if (!header) return null;
  const extended = /filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;]+)/i.exec(header);
  if (extended) {
    try {
      const decoded = sanitizeFilename(decodeURIComponent(extended[1].trim()));
      if (decoded) return decoded;
    } catch {
      // Fall back to plain filename parameter below.
    }
  }
  const quoted = /filename\s*=\s*"([^"]+)"/i.exec(header);
  if (quoted) return sanitizeFilename(quoted[1]);
  const bare = /filename\s*=\s*([^;\s]+)/i.exec(header);
  if (bare) return sanitizeFilename(bare[1]);
  return null;
}

export function buildEventOsaPath(eventId: string, format: OsaExportFormat): string {
  return `/events/${encodeURIComponent(eventId)}/osa?format=${format}`;
}

export function buildCaseOsaPath(caseId: string, format: OsaExportFormat): string {
  return `/cases/${encodeURIComponent(caseId)}/osa?format=${format}`;
}

export function buildSourceOsaPath(sourceId: string, format: OsaExportFormat): string {
  return `/sources/${encodeURIComponent(sourceId)}/osa?format=${format}`;
}

export function buildEventsOsaPath(
  format: OsaExportFormat,
  params: OsaEventsExportParams = {},
): string {
  const query = new URLSearchParams({ format });
  appendEventFilterParams(query, params);
  const trimmedQ = params.q?.trim();
  if (trimmedQ) query.set("q", trimmedQ);
  if (params.bbox) query.set("bbox", params.bbox);
  for (const id of params.ids ?? []) {
    if (id) query.append("ids", id);
  }
  for (const conflictId of params.conflictIds ?? []) {
    if (conflictId) query.append("conflict_id", conflictId);
  }
  return `/events/osa?${query.toString()}`;
}

/** Mirrors backend `services/osa/export.py` exportability checks (coordinates and a link or media source). */
export function isEventOsaExportable(
  event: Pick<EventDetail, "coords" | "sources">,
): boolean {
  return (
    event.coords !== null &&
    event.sources.some((source) => source.links.length > 0 || source.media !== null)
  );
}

export function isOsaImportFile(file: Pick<File, "name" | "type">): boolean {
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".osa.json") || lower.endsWith(".json") || lower.endsWith(".osa.zip") || lower.endsWith(".zip")) {
    return true;
  }
  return (
    file.type === "application/json" ||
    file.type === "application/zip" ||
    file.type === "application/x-zip-compressed"
  );
}

function parseValidationIssues(body: unknown): OsaValidationIssue[] {
  if (!body || typeof body !== "object" || !("detail" in body)) return [];
  const detail = (body as { detail: unknown }).detail;
  if (!detail || typeof detail !== "object" || !("errors" in detail)) return [];
  const errors = (detail as { errors: unknown }).errors;
  if (!Array.isArray(errors)) return [];
  const issues: OsaValidationIssue[] = [];
  for (const item of errors) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const message = typeof rec.message === "string" ? rec.message : "";
    if (!message) continue;
    issues.push({
      code: typeof rec.code === "string" ? rec.code : "invalid",
      path: typeof rec.path === "string" ? rec.path : "$",
      message,
    });
  }
  return issues;
}

function parseOsaFailure(res: Response, body: unknown): ApiError {
  const { error, code } = readResponse(res.status, body, retryAfterSeconds(res));
  const friendly = code ? CODED_MESSAGES[code] : undefined;
  const readable =
    friendly && (!error.message || error.message === "Something went wrong.")
      ? plainError(friendly)
      : error;
  const sessionRejected = res.status === 401 && reportSessionRejected();
  const issues = parseValidationIssues(body);
  if (issues.length > 0) {
    return new OsaImportError(
      errorText(readable),
      res.status,
      code,
      sessionRejected,
      readable,
      issues,
    );
  }
  return new ApiError(errorText(readable), res.status, code, sessionRejected, readable);
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const blobUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = blobUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 0);
}

export async function downloadOsa(path: string, fallbackFilename: string): Promise<string> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { credentials: "include" });
  } catch {
    throw new ApiError(errorText(NO_ANSWER), 0, null, false, NO_ANSWER);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw parseOsaFailure(res, body);
  }
  const filename =
    parseContentDispositionFilename(res.headers.get("Content-Disposition")) ?? fallbackFilename;
  const blob = await res.blob();
  triggerBlobDownload(blob, filename);
  return filename;
}

export function downloadEventOsa(eventId: string, format: OsaExportFormat): Promise<string> {
  return downloadOsa(buildEventOsaPath(eventId, format), `event-${eventId}.osa.${format}`);
}

export function downloadCaseOsa(caseId: string, format: OsaExportFormat): Promise<string> {
  return downloadOsa(buildCaseOsaPath(caseId, format), `case-${caseId}.osa.${format}`);
}

export function downloadSourceOsa(sourceId: string, format: OsaExportFormat): Promise<string> {
  return downloadOsa(buildSourceOsaPath(sourceId, format), `source-${sourceId}.osa.${format}`);
}

export function downloadEventsOsa(
  format: OsaExportFormat,
  params: OsaEventsExportParams = {},
): Promise<string> {
  return downloadOsa(buildEventsOsaPath(format, params), `vidit-events.osa.${format}`);
}

export async function importOsaFile(
  file: File,
  options?: { conflictId?: string },
): Promise<OsaImportResult> {
  const form = new FormData();
  form.append("file", file);
  if (options?.conflictId) {
    form.append("conflict_id", options.conflictId);
  }
  const headers: Record<string, string> = {};
  const csrf = readCsrfToken();
  if (csrf) {
    headers[CSRF_HEADER] = csrf;
  }
  const path = "/osa/import";
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: "POST",
      credentials: "include",
      headers,
      body: form,
    });
  } catch {
    throw new ApiError(errorText(NO_ANSWER), 0, null, false, NO_ANSWER);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw parseOsaFailure(res, body);
  }
  return (await res.json()) as OsaImportResult;
}
