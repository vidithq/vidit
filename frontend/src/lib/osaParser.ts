import { strFromU8, unzipSync } from "fflate";

import { caseSpanLabel } from "@/lib/cases";
import { conflictLabel } from "@/lib/conflicts";
import { createTrackedObjectUrl, revokeTrackedObjectUrls } from "@/lib/files";
import { safeHostname } from "@/lib/format";
import {
  CAPTURE_DEVICES,
  isEvidenceRole,
  SOURCE_ROLES,
  type CaptureDevice,
  type ClipRange,
  type SourceRole,
} from "@/lib/sources";
import type { ArchivedLink, Conflict } from "@/types";

export type OsaPackageKind = "single-event" | "case-or-multi" | "sources-only";

export interface ParsedOsaMedia {
  sha256: string;
  mime: string;
  kind: "image" | "video";
  filename: string;
  file: File | null;
  previewUrl: string | null;
}

export interface ParsedOsaLink {
  url: string;
  postedAt: string | null;
  postedAtPrecision: "instant" | "day";
  snapshotUrl: string | null;
  archivedAt: string | null;
  provider: ArchivedLink["provider"] | null;
}

export interface ParsedOsaSource {
  osaId: string;
  title: string;
  captureDevice: CaptureDevice | null;
  capturedAt: string | null;
  capturePosition: { lat: number; lng: number } | null;
  isGraphic: boolean;
  links: ParsedOsaLink[];
  tagNames: string[];
  media: ParsedOsaMedia | null;
}

export interface ParsedOsaEventSourceRef {
  source: ParsedOsaSource;
  role: SourceRole | null;
  clips: ClipRange[] | null;
  cameraPosition: { lat: number; lng: number } | null;
  capturedAt: string | null;
}

export interface ParsedOsaEvent {
  osaId: string;
  title: string;
  coords: { lat: number; lng: number } | null;
  occurredDate: string | null;
  occurredTime: string | null;
  topics: string[];
  matchedConflicts: Conflict[];
  tagNames: string[];
  proofMarkdown: string;
  proofMedia: ParsedOsaMedia[];
  sources: ParsedOsaEventSourceRef[];
}

export interface ParsedOsaCase {
  osaId: string;
  title: string;
  description: string;
  eventIds: string[];
  sourceIds: string[];
  dateSpan: string | null;
}

export interface ParsedOsaPackage {
  kind: OsaPackageKind;
  fileName: string;
  isZip: boolean;
  events: ParsedOsaEvent[];
  sources: ParsedOsaSource[];
  cases: ParsedOsaCase[];
  unattachedSources: ParsedOsaSource[];
  revoke: () => void;
}

export interface OsaEventReadiness {
  status: "geolocated" | "draft";
  missing: string[];
  conflictNames: string[];
}

export class OsaParseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OsaParseError";
  }
}

const MIME_EXTENSIONS: Record<string, string> = {
  "image/jpeg": ".jpg",
  "image/png": ".png",
  "image/webp": ".webp",
  "image/gif": ".gif",
  "video/mp4": ".mp4",
  "video/webm": ".webm",
  "video/quicktime": ".mov",
};

const VALID_PROVIDERS = new Set<ArchivedLink["provider"]>([
  "wayback",
  "archive_today",
  "ghostarchive",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is string => typeof item === "string" && item.trim() !== "")
    .map((s) => s.trim());
}

function parseOccurredDateTime(value: string): { date: string | null; time: string | null } {
  const bound = value
    .trim()
    .split("/")
    .map((part) => part.trim())
    .find((part) => part !== "" && part !== "..");
  if (!bound) return { date: null, time: null };

  const cleanedDay = bound.replace(/[~?%]+$/, "");
  if (/^\d{4}-\d{2}-\d{2}$/.test(cleanedDay)) {
    return { date: cleanedDay, time: null };
  }
  const parsed = new Date(bound);
  if (Number.isNaN(parsed.getTime())) {
    const prefix = /^(\d{4}-\d{2}-\d{2})/.exec(cleanedDay);
    return { date: prefix ? prefix[1] : null, time: null };
  }
  const iso = parsed.toISOString();
  return {
    date: iso.slice(0, 10),
    time: bound.includes("T") || bound.includes(" ") ? iso.slice(11, 16) : null,
  };
}

function isZipBytes(bytes: Uint8Array, file: Pick<File, "name" | "type">): boolean {
  if (
    bytes.length >= 4 &&
    bytes[0] === 0x50 &&
    bytes[1] === 0x4b &&
    bytes[2] === 0x03 &&
    bytes[3] === 0x04
  ) {
    return true;
  }
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".zip")) return true;
  return file.type === "application/zip" || file.type === "application/x-zip-compressed";
}

function parseMediaEntry(
  raw: unknown,
  zipFiles: Map<string, Uint8Array>,
  objectUrls: string[],
): ParsedOsaMedia | null {
  if (!isRecord(raw)) return null;
  const sha256 = asString(raw.sha256)?.toLowerCase();
  const mime = asString(raw.mime)?.toLowerCase();
  if (!sha256 || !mime) return null;

  const originalSha = asString(raw.original_sha256)?.toLowerCase();
  const bundled = zipFiles.get(sha256) ?? (originalSha ? zipFiles.get(originalSha) : undefined);
  const kind: "image" | "video" = mime.startsWith("video/") ? "video" : "image";
  const ext = MIME_EXTENSIONS[mime] ?? (kind === "video" ? ".mp4" : ".jpg");
  const filename = asString(raw.filename) ?? `${sha256.slice(0, 12)}${ext}`;

  if (!bundled) {
    return { sha256, mime, kind, filename, file: null, previewUrl: null };
  }

  // Copy into a dedicated ArrayBuffer so BlobPart strict typing succeeds across runtimes.
  const copy = new Uint8Array(bundled.byteLength);
  copy.set(bundled);
  const blob = new Blob([copy], { type: mime });
  const file = new File([blob], filename, { type: mime });
  const previewUrl = createTrackedObjectUrl(blob, objectUrls);

  return { sha256, mime, kind, filename, file, previewUrl };
}

function parseLinks(raw: unknown): ParsedOsaLink[] {
  if (!Array.isArray(raw)) return [];
  const links: ParsedOsaLink[] = [];
  for (const item of raw) {
    if (!isRecord(item)) continue;
    const url = asString(item.url);
    if (!url) continue;
    const postedRaw = asString(item.posted_at);
    const postedAtPrecision: "instant" | "day" =
      postedRaw && /^\d{4}-\d{2}-\d{2}$/.test(postedRaw) ? "day" : "instant";
    const archive = isRecord(item.archive) ? item.archive : null;
    const snapshotUrl = archive ? asString(archive.url) : null;
    const rawProvider = archive ? asString(archive.provider) : null;
    const provider =
      rawProvider && VALID_PROVIDERS.has(rawProvider as ArchivedLink["provider"])
        ? (rawProvider as ArchivedLink["provider"])
        : null;
    links.push({
      url,
      postedAt: postedRaw,
      postedAtPrecision,
      snapshotUrl,
      archivedAt: archive ? asString(archive.archived_at) : null,
      provider,
    });
  }
  return links;
}

function matchConflicts(topics: string[], conflicts: Conflict[]): Conflict[] {
  if (topics.length === 0 || conflicts.length === 0) return [];
  const byQid = new Map<string, Conflict>();
  const byName = new Map<string, Conflict>();
  for (const conflict of conflicts) {
    if (conflict.wikidata_id) byQid.set(conflict.wikidata_id.toUpperCase(), conflict);
    byName.set(conflict.name.toLowerCase(), conflict);
  }
  const matched = new Map<string, Conflict>();
  for (const topic of topics) {
    const found = byQid.get(topic.toUpperCase()) ?? byName.get(topic.toLowerCase());
    if (found) matched.set(found.id, found);
  }
  return [...matched.values()];
}

export function matchEventConflicts(event: ParsedOsaEvent, conflicts: Conflict[]): ParsedOsaEvent {
  if (event.topics.length === 0 || conflicts.length === 0) return event;
  return { ...event, matchedConflicts: matchConflicts(event.topics, conflicts) };
}

function normalizeZipPath(rawPath: string): string {
  return rawPath.replace(/^\.\//, "");
}

function extractArchive(bytes: Uint8Array): {
  document: Record<string, unknown>;
  files: Map<string, Uint8Array>;
} {
  let entries: Record<string, Uint8Array>;
  try {
    entries = unzipSync(bytes);
  } catch {
    throw new OsaParseError("This archive is not a valid ZIP file.");
  }

  let docBytes: Uint8Array | null = null;
  const files = new Map<string, Uint8Array>();

  for (const [rawPath, data] of Object.entries(entries)) {
    const path = normalizeZipPath(rawPath);
    if (path === "document.osa.json" || path.endsWith("/document.osa.json")) {
      if (!docBytes || path === "document.osa.json") docBytes = data;
      continue;
    }
    const filesIdx = path.indexOf("files/");
    if (filesIdx !== -1) {
      const rest = path.slice(filesIdx + "files/".length);
      if (rest && !rest.endsWith("/")) {
        const digest = rest.split(".", 1)[0].toLowerCase();
        if (digest) files.set(digest, data);
      }
    }
  }

  if (!docBytes) {
    throw new OsaParseError("The OSA archive does not contain document.osa.json.");
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(strFromU8(docBytes));
  } catch {
    throw new OsaParseError("document.osa.json inside the archive is not valid JSON.");
  }
  if (!isRecord(parsed)) {
    throw new OsaParseError("document.osa.json must contain a JSON object.");
  }
  return { document: parsed, files };
}

async function readFileBytes(file: File): Promise<Uint8Array> {
  if (typeof file.arrayBuffer === "function") {
    return new Uint8Array(await file.arrayBuffer());
  }
  const text = await file.text();
  return new TextEncoder().encode(text);
}

/** Parse a local `.osa.json` or `.osa.zip` file for preview and staging before import. */
export async function parseOsaFile(
  file: File,
  conflicts: Conflict[] = [],
): Promise<ParsedOsaPackage> {
  const bytes = await readFileBytes(file);
  const zip = isZipBytes(bytes, file);

  let document: Record<string, unknown>;
  let zipFiles = new Map<string, Uint8Array>();

  if (zip) {
    const extracted = extractArchive(bytes);
    document = extracted.document;
    zipFiles = extracted.files;
  } else {
    let parsed: unknown;
    try {
      parsed = JSON.parse(new TextDecoder().decode(bytes));
    } catch {
      throw new OsaParseError("This file is not valid JSON.");
    }
    if (!isRecord(parsed)) {
      throw new OsaParseError("An OSA document must be a JSON object.");
    }
    document = parsed;
  }

  if (document.events !== undefined && !Array.isArray(document.events)) {
    throw new OsaParseError("The OSA document's events field must be an array.");
  }
  if (document.sources !== undefined && !Array.isArray(document.sources)) {
    throw new OsaParseError("The OSA document's sources field must be an array.");
  }
  if (document.cases !== undefined && !Array.isArray(document.cases)) {
    throw new OsaParseError("The OSA document's cases field must be an array.");
  }

  const rawSources = Array.isArray(document.sources) ? document.sources : [];
  const rawEvents = Array.isArray(document.events) ? document.events : [];
  const rawCases = Array.isArray(document.cases) ? document.cases : [];

  if (rawEvents.length === 0 && rawCases.length === 0 && rawSources.length === 0) {
    throw new OsaParseError("This OSA file contains no events, cases, or sources.");
  }

  const objectUrls: string[] = [];
  const revoke = () => revokeTrackedObjectUrls(objectUrls);

  const sourcesById = new Map<string, ParsedOsaSource>();
  const sources: ParsedOsaSource[] = [];

  for (let i = 0; i < rawSources.length; i++) {
    const raw = rawSources[i];
    if (!isRecord(raw)) continue;
    const osaId = asString(raw.id) ?? `source-${i + 1}`;
    const rawDevice = asString(raw.capture_device);
    const captureDevice =
      rawDevice && CAPTURE_DEVICES.includes(rawDevice as CaptureDevice)
        ? (rawDevice as CaptureDevice)
        : null;
    const rawPos = isRecord(raw.capture_position) ? raw.capture_position : null;
    const posLat = rawPos ? asNumber(rawPos.lat) : null;
    const posLng = rawPos ? asNumber(rawPos.lng) : null;

    const parsedSource: ParsedOsaSource = {
      osaId,
      title: asString(raw.title) ?? "",
      captureDevice,
      capturedAt: asString(raw.captured_at),
      capturePosition: posLat !== null && posLng !== null ? { lat: posLat, lng: posLng } : null,
      isGraphic: raw.graphic === true || raw.is_graphic === true,
      links: parseLinks(raw.links),
      tagNames: asStringList(raw.tags),
      media: parseMediaEntry(raw.media, zipFiles, objectUrls),
    };
    sources.push(parsedSource);
    sourcesById.set(osaId, parsedSource);
  }

  const eventsById = new Map<string, ParsedOsaEvent>();
  const events: ParsedOsaEvent[] = [];
  const eventReferencedSourceIds = new Set<string>();

  for (let i = 0; i < rawEvents.length; i++) {
    const raw = rawEvents[i];
    if (!isRecord(raw)) continue;
    const osaId = asString(raw.id) ?? `event-${i + 1}`;
    const loc = isRecord(raw.location) ? raw.location : null;
    const lat = loc ? asNumber(loc.lat) : null;
    const lng = loc ? asNumber(loc.lng) : null;

    let occurredDate: string | null = null;
    let occurredTime: string | null = null;
    if (Array.isArray(raw.time)) {
      const occurred = raw.time.find(
        (entry) => isRecord(entry) && (entry.role === undefined || entry.role === "occurred"),
      );
      if (isRecord(occurred) && typeof occurred.value === "string") {
        const dt = parseOccurredDateTime(occurred.value);
        occurredDate = dt.date;
        occurredTime = dt.time;
      }
    }

    // A source's capture time is the first observed statement that names it and holds an instant.
    const capturedBySource = new Map<string, string>();
    if (Array.isArray(raw.time)) {
      for (const entry of raw.time) {
        if (!isRecord(entry) || entry.role !== "observed") continue;
        const srcRef = asString(entry.source);
        const value = asString(entry.value);
        const isInstant =
          value !== null &&
          value.includes("T") &&
          !value.includes("/") &&
          !Number.isNaN(Date.parse(value));
        if (srcRef && isInstant && !capturedBySource.has(srcRef)) {
          capturedBySource.set(srcRef, value);
        }
      }
    }

    const proof = isRecord(raw.proof) ? raw.proof : null;
    const proofMarkdown = proof && typeof proof.text === "string" ? proof.text : "";
    const proofMedia: ParsedOsaMedia[] = [];
    if (proof && Array.isArray(proof.media)) {
      for (const m of proof.media) {
        const parsedMedia = parseMediaEntry(m, zipFiles, objectUrls);
        if (parsedMedia) proofMedia.push(parsedMedia);
      }
    }

    const cameraBySource = new Map<string, { lat: number; lng: number }>();
    if (proof && Array.isArray(proof.points)) {
      for (const pt of proof.points) {
        if (!isRecord(pt) || pt.role !== "camera") continue;
        const srcRef = asString(pt.source);
        const ptLat = asNumber(pt.lat);
        const ptLng = asNumber(pt.lng);
        if (srcRef && ptLat !== null && ptLng !== null && !cameraBySource.has(srcRef)) {
          cameraBySource.set(srcRef, { lat: ptLat, lng: ptLng });
        }
      }
    }

    const eventSources: ParsedOsaEventSourceRef[] = [];
    if (Array.isArray(raw.sources)) {
      for (const ref of raw.sources) {
        if (!isRecord(ref)) continue;
        const refId = asString(ref.id);
        if (!refId) continue;
        const source = sourcesById.get(refId);
        if (!source) continue;
        eventReferencedSourceIds.add(refId);
        const rawRole = asString(ref.role);
        const role =
          rawRole && SOURCE_ROLES.includes(rawRole as SourceRole)
            ? (rawRole as SourceRole)
            : null;
        const clips: ClipRange[] = [];
        if (Array.isArray(ref.clips)) {
          for (const entry of ref.clips) {
            if (!isRecord(entry)) continue;
            const start = asNumber(entry.start_s);
            const end = asNumber(entry.end_s);
            if (start !== null && end !== null && start >= 0 && end > start) {
              clips.push({ start_s: start, end_s: end });
            }
          }
        }
        eventSources.push({
          source,
          role,
          clips: clips.length > 0 ? clips : null,
          cameraPosition: cameraBySource.get(refId) ?? source.capturePosition,
          capturedAt: capturedBySource.get(refId) ?? source.capturedAt,
        });
      }
    }

    const topics = asStringList(raw.topics);
    const parsedEvent: ParsedOsaEvent = {
      osaId,
      title: asString(raw.title) ?? "Untitled event",
      coords: lat !== null && lng !== null ? { lat, lng } : null,
      occurredDate,
      occurredTime,
      topics,
      matchedConflicts: matchConflicts(topics, conflicts),
      tagNames: asStringList(raw.tags),
      proofMarkdown,
      proofMedia,
      sources: eventSources,
    };
    events.push(parsedEvent);
    eventsById.set(osaId, parsedEvent);
  }

  const cases: ParsedOsaCase[] = [];
  const collectedSourceIds = new Set<string>();

  for (let i = 0; i < rawCases.length; i++) {
    const raw = rawCases[i];
    if (!isRecord(raw)) continue;
    const osaId = asString(raw.id) ?? `case-${i + 1}`;
    const eventIds: string[] = [];
    if (Array.isArray(raw.events)) {
      for (const ref of raw.events) {
        const refId = isRecord(ref) ? asString(ref.id) : asString(ref);
        if (refId) eventIds.push(refId);
      }
    }
    const sourceIds: string[] = [];
    if (Array.isArray(raw.sources)) {
      for (const ref of raw.sources) {
        const refId = isRecord(ref) ? asString(ref.id) : asString(ref);
        if (refId && sourcesById.has(refId) && !eventReferencedSourceIds.has(refId)) {
          sourceIds.push(refId);
          collectedSourceIds.add(refId);
        }
      }
    }

    const dates = eventIds
      .map((id) => eventsById.get(id)?.occurredDate ?? null)
      .filter((d): d is string => d !== null)
      .sort();
    const dateSpan = dates.length > 0 ? caseSpanLabel(dates[0], dates[dates.length - 1]) : null;

    cases.push({
      osaId,
      title: asString(raw.title) ?? "Untitled case",
      description: asString(raw.description) ?? "",
      eventIds,
      sourceIds,
      dateSpan,
    });
  }

  const unattachedIds = new Set<string>(collectedSourceIds);
  for (const src of sources) {
    if (!eventReferencedSourceIds.has(src.osaId)) {
      unattachedIds.add(src.osaId);
    }
  }
  const unattachedSources = [...unattachedIds]
    .map((id) => sourcesById.get(id))
    .filter((s): s is ParsedOsaSource => s !== undefined);

  let kind: OsaPackageKind;
  if (events.length === 1 && cases.length === 0) {
    kind = "single-event";
  } else if (cases.length >= 1 || events.length >= 2) {
    kind = "case-or-multi";
  } else {
    kind = "sources-only";
  }

  return {
    kind,
    fileName: file.name,
    isZip: zip,
    events,
    sources,
    cases,
    unattachedSources,
    revoke,
  };
}

/**
 * Mirrors backend `services/events/sources.py::publish_floor_missing` and
 * `services/osa/importing.py`; change both.
 */
export function evaluateOsaEventStatus(
  event: ParsedOsaEvent,
  defaultConflict: Conflict | null,
): OsaEventReadiness {
  const conflictsMap = new Map<string, Conflict>();
  for (const conflict of event.matchedConflicts) conflictsMap.set(conflict.id, conflict);
  if (defaultConflict) conflictsMap.set(defaultConflict.id, defaultConflict);
  const resolvedConflicts = [...conflictsMap.values()];

  const hasCoords = event.coords !== null;
  const hasConflict = resolvedConflicts.length > 0;
  const holdsFile = (ref: (typeof event.sources)[number]) =>
    ref.source.media !== null && ref.source.media.file !== null;
  const hasEvidenceFile = event.sources.some((ref) => isEvidenceRole(ref.role) && holdsFile(ref));
  const roleMissing =
    !event.sources.some((ref) => isEvidenceRole(ref.role)) && event.sources.some(holdsFile);
  const hasProofImage = event.proofMedia.some((media) => media.file !== null && media.kind === "image");

  const missing: string[] = [];
  if (!hasCoords) missing.push("Missing coordinates");
  if (!hasConflict) missing.push("Missing conflict");
  if (!hasEvidenceFile) missing.push(roleMissing ? "Missing source role" : "Missing source file");
  if (!hasProofImage) missing.push("Missing proof image");

  return {
    status: missing.length === 0 ? "geolocated" : "draft",
    missing,
    conflictNames: resolvedConflicts.map(conflictLabel),
  };
}

export function osaSourceLabel(source: ParsedOsaSource): string {
  if (source.title) return source.title;
  const host = source.links[0]?.url ? safeHostname(source.links[0].url) : "";
  return host || source.media?.filename || "Untitled source";
}

function escapeHtml(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function inlineMarkdownToHtml(line: string): string {
  const escaped = escapeHtml(line);
  return escaped
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/~~([^~]+)~~/g, "<s>$1</s>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

/** Convert OSA CommonMark proof text plus staged image URLs to HTML for the proof editor. */
export function osaMarkdownToEditorHtml(markdown: string, imageUrls: string[] = []): string {
  const blocks: string[] = [];
  const trimmed = markdown.trim();
  if (trimmed) {
    for (const chunk of trimmed.split(/\n{2,}/)) {
      const lines = chunk.split("\n").map((l) => l.trimEnd());
      if (lines.length === 1 && /^###\s+/.test(lines[0])) {
        blocks.push(`<h3>${inlineMarkdownToHtml(lines[0].replace(/^###\s+/, ""))}</h3>`);
      } else if (lines.length === 1 && /^#{1,2}\s+/.test(lines[0])) {
        blocks.push(`<h2>${inlineMarkdownToHtml(lines[0].replace(/^#{1,2}\s+/, ""))}</h2>`);
      } else if (lines.every((l) => /^[-*]\s+/.test(l))) {
        const items = lines
          .map((l) => `<li>${inlineMarkdownToHtml(l.replace(/^[-*]\s+/, ""))}</li>`)
          .join("");
        blocks.push(`<ul>${items}</ul>`);
      } else {
        blocks.push(`<p>${lines.map(inlineMarkdownToHtml).join("<br>")}</p>`);
      }
    }
  }
  for (const url of imageUrls) {
    blocks.push(`<img src="${escapeHtml(url)}" alt="">`);
  }
  return blocks.join("");
}
