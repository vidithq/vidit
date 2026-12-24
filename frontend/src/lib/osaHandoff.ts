import { consumeSessionJson, writeSessionJson } from "@/lib/clientStorage";
import type { EventFormDraft } from "@/lib/events";
import { toDateUTC, toTimeUTC } from "@/lib/format";
import {
  osaMarkdownToEditorHtml,
  type ParsedOsaEvent,
  type ParsedOsaSource,
} from "@/lib/osaParser";
import {
  blankLink,
  newSourceDraft,
  seedCapturedDateTime,
  uploadProofImage,
  uploadSourceFile,
  type ClipRange,
  type LinkDraft,
  type SourceDraft,
  type SourceRole,
} from "@/lib/sources";
import type { Tag } from "@/types";

export interface SubmitHandoff {
  draft: EventFormDraft;
  label: string;
  warnings: string[];
}

const STORAGE_KEY = "vidit:osa-submit-handoff";
const HANDOFF_TTL_MS = 15 * 60 * 1000;

let memoryHandoff: (SubmitHandoff & { at: number }) | null = null;

export function setSubmitHandoff(handoff: SubmitHandoff): void {
  const stamped = { ...handoff, at: Date.now() };
  memoryHandoff = stamped;
  writeSessionJson(STORAGE_KEY, stamped);
}

export function consumeSubmitHandoff(): SubmitHandoff | null {
  const now = Date.now();
  let candidate = memoryHandoff;
  memoryHandoff = null;

  const stored = consumeSessionJson(STORAGE_KEY);
  if (!candidate && stored && typeof stored === "object") {
    const parsed = stored as Partial<SubmitHandoff & { at: number }>;
    if (parsed.draft && typeof parsed.label === "string" && typeof parsed.at === "number") {
      candidate = {
        draft: parsed.draft,
        label: parsed.label,
        warnings: Array.isArray(parsed.warnings)
          ? parsed.warnings.filter((w): w is string => typeof w === "string")
          : [],
        at: parsed.at,
      };
    }
  }

  if (!candidate || now - candidate.at > HANDOFF_TTL_MS) return null;
  return { draft: candidate.draft, label: candidate.label, warnings: candidate.warnings };
}

function matchTagIds(names: string[], catalogue: Tag[]): string[] {
  if (names.length === 0 || catalogue.length === 0) return [];
  const byName = new Map(catalogue.map((tag) => [tag.name.toLowerCase(), tag.id]));
  const ids = new Set<string>();
  for (const name of names) {
    const found = byName.get(name.toLowerCase());
    if (found) ids.add(found);
  }
  return [...ids];
}

function linksToDrafts(source: ParsedOsaSource): LinkDraft[] {
  if (source.links.length === 0) {
    return [blankLink()];
  }
  return source.links.map((link) => ({
    url: link.url,
    postedDate: toDateUTC(link.postedAt),
    postedTime: link.postedAtPrecision === "day" ? "" : toTimeUTC(link.postedAt),
    snapshotUrl: link.snapshotUrl ?? "",
    stored: null,
  }));
}

async function stageParsedSource(
  source: ParsedOsaSource,
  role: SourceRole,
  clips: ClipRange[] | null,
  cameraPosition: { lat: number; lng: number } | null,
  capturedAt: string | null,
  tags: Tag[],
  warnings: string[],
): Promise<SourceDraft> {
  const base = newSourceDraft();
  let file: SourceDraft["file"] = null;

  if (source.media) {
    if (source.media.file) {
      try {
        const uploads = await uploadSourceFile(source.media.file);
        if (uploads[0]) {
          file = { state: "staged", upload: uploads[0] };
        }
      } catch {
        warnings.push(
          `Could not stage media file ${source.media.filename}. Upload it manually below.`,
        );
      }
    } else {
      warnings.push(
        `Source media ${source.media.filename} was not bundled in this file. Upload it manually below.`,
      );
    }
  }

  const pos = cameraPosition ?? source.capturePosition;
  return {
    ...base,
    title: source.title,
    role,
    clips,
    captureDevice: source.captureDevice,
    ...seedCapturedDateTime(capturedAt),
    storedCapturedAt: capturedAt,
    captureLat: pos ? String(pos.lat) : "",
    captureLng: pos ? String(pos.lng) : "",
    isGraphic: source.isGraphic,
    graphicLocked: false,
    links: linksToDrafts(source),
    tagIds: matchTagIds(source.tagNames, tags),
    file,
  };
}

/** Stage bundled source and proof files from a single-event OSA package into an EventFormDraft. */
export async function stageOsaEventToDraft(
  event: ParsedOsaEvent,
  options: { fileName: string; tags: Tag[]; conflictId?: string | null },
): Promise<SubmitHandoff> {
  const warnings: string[] = [];

  const sourceDrafts: SourceDraft[] = [];
  for (const ref of event.sources) {
    sourceDrafts.push(
      await stageParsedSource(
        ref.source,
        ref.role ?? "direct",
        ref.clips,
        ref.cameraPosition,
        ref.capturedAt,
        options.tags,
        warnings,
      ),
    );
  }
  if (sourceDrafts.length === 0) {
    sourceDrafts.push(newSourceDraft());
  }

  const proofUrls: string[] = [];
  for (const media of event.proofMedia) {
    if (!media.file) {
      warnings.push(
        `Proof image ${media.filename} was not bundled in this file. Add it to the proof editor below.`,
      );
      continue;
    }
    try {
      const uploads = await uploadProofImage(media.file);
      for (const upload of uploads) {
        proofUrls.push(upload.storage_url);
      }
    } catch {
      warnings.push(`Could not stage proof image ${media.filename}. Add it manually below.`);
    }
  }

  const proofHtml = osaMarkdownToEditorHtml(event.proofMarkdown, proofUrls);
  const conflictIds = new Set(event.matchedConflicts.map((c) => c.id));
  if (options.conflictId) conflictIds.add(options.conflictId);

  return {
    draft: {
      title: event.title,
      lat: event.coords ? String(event.coords.lat) : "",
      lng: event.coords ? String(event.coords.lng) : "",
      sources: sourceDrafts,
      eventDate: event.occurredDate ?? "",
      eventTime: event.occurredTime ?? "",
      proof: proofHtml || null,
      tagIds: matchTagIds(event.tagNames, options.tags),
      conflictIds: [...conflictIds],
      siteLinks: [],
    },
    label: `Loaded from ${options.fileName}`,
    warnings,
  };
}

/** Stage bundled media from a sources-only OSA package into a fresh EventFormDraft. */
export async function stageOsaSourcesToDraft(
  sources: ParsedOsaSource[],
  options: { fileName: string; tags: Tag[] },
): Promise<SubmitHandoff> {
  const warnings: string[] = [];
  const drafts: SourceDraft[] = [];
  for (const source of sources) {
    drafts.push(
      await stageParsedSource(
        source,
        "direct",
        null,
        source.capturePosition,
        source.capturedAt,
        options.tags,
        warnings,
      ),
    );
  }
  if (drafts.length === 0) drafts.push(newSourceDraft());

  return {
    draft: {
      title: "",
      lat: "",
      lng: "",
      sources: drafts,
      eventDate: "",
      eventTime: "",
      proof: null,
      tagIds: [],
      conflictIds: [],
      siteLinks: [],
    },
    label: `Loaded from ${options.fileName}`,
    warnings,
  };
}
