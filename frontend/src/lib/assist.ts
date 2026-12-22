import { ApiError, apiFetch, apiSend } from "./api";
import type { components } from "./api-types";
import type { ErrorCode } from "./errors";
import { triggerBlobDownload } from "./files";
import { safeHostname } from "./format";
import type { DisplayMedia } from "./mediaUrls";
import { parseContentDispositionFilename } from "./osa";
import {
  setSubmitHandoff,
  stageOsaEventToDraft,
  stageOsaSourcesToDraft,
  type SubmitHandoff,
} from "./osaHandoff";
import { matchEventConflicts, parseOsaFile } from "./osaParser";
import type { Conflict, Tag } from "@/types";

export type AssistConfigRead = components["schemas"]["AssistConfigRead"];
export type AssistQuotaRead = components["schemas"]["AssistQuotaRead"];
export type AssistShotRead = components["schemas"]["AssistShotRead"];
type AssistClipRange = components["schemas"]["AssistClipRange"];
export type AssistShotsRead = components["schemas"]["AssistShotsRead"];
export type AssistShotsRequest = components["schemas"]["AssistShotsRequest"];
export type AssistRunCreate = components["schemas"]["AssistRunCreate"];
export type AssistRunRead = components["schemas"]["AssistRunRead"];
export type AssistRunListItem = components["schemas"]["AssistRunListItem"];
export type AssistDraftCreateRead = components["schemas"]["AssistDraftCreateRead"];
type AssistCircleArea = components["schemas"]["AssistCircleArea"];
type AssistPolygonArea = components["schemas"]["AssistPolygonArea"];
export type AssistSearchArea = AssistCircleArea | AssistPolygonArea;

export type AssistMode = AssistRunCreate["mode"];
export type AssistSourceKind = AssistRunCreate["source_kind"];
export type AssistStatus = AssistRunRead["status"];
export type AssistOutcome = NonNullable<AssistRunRead["outcome"]>;

type AssistBadgeTone = "accent" | "secondary" | "neutral" | "danger" | "warning";

export const ASSIST_CONTEXT_MAX_LEN = 3000;
export const ASSIST_RADIUS_MIN_M = 250;
export const ASSIST_RADIUS_MAX_M = 25_000;
export const ASSIST_RADIUS_DEFAULT_M = 2_500;
export const ASSIST_RADIUS_PRESETS = [250, 500, 1_000, 2_500, 5_000, 10_000, 25_000] as const;

export const ASSIST_MODE_LABELS: Record<AssistMode, string> = {
  geolocate: "Geolocate",
  prove: "Build proof",
};

export const ASSIST_SOURCE_KIND_LABELS: Record<AssistSourceKind, string> = {
  link: "Link",
  upload: "Upload",
  source: "Vidit source",
  osa: "OSA file",
};

const ASSIST_PROGRESS_STEP_COUNT = 4;

export function assistProgressSteps(mode: AssistMode): readonly string[] {
  return [
    "Prepare media",
    mode === "prove" ? "Verify target location" : "Geolocate footage",
    "Compose visual proof",
    "Package result",
  ];
}

export function assistConfigPath(): string {
  return "/assist/config";
}

export function assistShotsPath(): string {
  return "/assist/shots";
}

export function assistRunsPath(params?: {
  author?: string;
  limit?: number;
  offset?: number;
}): string {
  const qs = new URLSearchParams();
  if (params?.author?.trim()) qs.set("author", params.author.trim());
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return query ? `/assist/runs?${query}` : "/assist/runs";
}

export function assistRunPath(id: string): string {
  return `/assist/runs/${encodeURIComponent(id)}`;
}

export function assistRunOsaPath(id: string): string {
  return `${assistRunPath(id)}/osa`;
}

export function assistRunDraftPath(id: string): string {
  return `${assistRunPath(id)}/draft`;
}

export function isAssistRunActive(status: AssistStatus): boolean {
  return status === "queued" || status === "running";
}

export function assistStatusBadge(
  status: AssistStatus,
  outcome?: AssistOutcome | null,
  mode?: AssistMode,
  hasUnverifiedLocation = false,
): { label: string; tone: AssistBadgeTone } {
  if (status === "succeeded") {
    if (outcome === "place") {
      return { label: mode === "prove" ? "Verified" : "Place found", tone: "accent" };
    }
    if (outcome === "area" && mode !== "prove") return { label: "Search lead", tone: "neutral" };
    return { label: mode === "prove" || hasUnverifiedLocation ? "Unverified" : "Not found", tone: "neutral" };
  }
  if (status === "running") return { label: "Running", tone: "secondary" };
  if (status === "queued") return { label: "Queued", tone: "neutral" };
  if (status === "failed") return { label: "Failed", tone: "danger" };
  return { label: "Cancelled", tone: "neutral" };
}

export function assistRunPreview(run: AssistRunListItem): DisplayMedia | null {
  const first = run.source_media?.[0];
  if ((first?.source_index ?? 0) === 0) {
    if (first?.kind === "video") {
      return { storage_url: first.url, kind: "video", role: "source" };
    }
    const image = run.thumbnail_url ?? first?.url;
    if (image) return { storage_url: image, kind: "image", role: "source", hasDerivatives: false };
  }
  return run.proof_image_url
    ? { storage_url: run.proof_image_url, kind: "image", role: "proof" }
    : null;
}

export function assistRunDisplayTitle(
  run: Pick<AssistRunListItem, "title" | "mode" | "source_url">,
): string {
  const title = run.title?.trim();
  if (title) return title;
  if (run.source_url) {
    const host = safeHostname(run.source_url);
    if (host) return host;
  }
  return run.mode === "prove" ? "Proof run" : "Geolocation run";
}

export function formatAssistDuration(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded}s`;
  const totalMinutes = Math.floor(rounded / 60);
  const remSeconds = rounded % 60;
  if (totalMinutes < 60) {
    return remSeconds > 0 ? `${totalMinutes}m ${remSeconds}s` : `${totalMinutes}m`;
  }
  const hours = Math.floor(totalMinutes / 60);
  const remMinutes = totalMinutes % 60;
  return remMinutes > 0 ? `${hours}h ${remMinutes}m` : `${hours}h`;
}

export function formatTimecode(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds) : 0;
  const hours = Math.floor(safe / 3600);
  const mins = Math.floor((safe % 3600) / 60);
  const secs = safe % 60;
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

export function formatShotRangeLabel(shot: Pick<AssistShotRead, "start_s" | "end_s">): string {
  const startLabel = formatTimecode(shot.start_s);
  const endLabel = formatTimecode(shot.end_s);
  if (startLabel === endLabel && shot.end_s > shot.start_s) {
    return `${shot.start_s.toFixed(1)}s -> ${shot.end_s.toFixed(1)}s`;
  }
  return `${startLabel} -> ${endLabel}`;
}

function formatClipTimecode(seconds: number): string {
  const tenths = Math.round(seconds * 10);
  return `${formatTimecode(Math.floor(tenths / 10))}.${tenths % 10}`;
}

export function formatClip(clip: AssistClipRange): string {
  return `${formatClipTimecode(clip.start_s)} -> ${formatClipTimecode(clip.end_s)}`;
}

export function mergePostTextWithContext(
  current: string,
  postText: string,
  prefillNote: string,
): string {
  const cleanPost = postText.trim();
  if (!cleanPost) return current;
  if (!current.trim()) return cleanPost.slice(0, ASSIST_CONTEXT_MAX_LEN);
  const cleanNote = prefillNote.trim();
  if (!cleanNote || current.trim() !== cleanNote) return current;
  const noteBlock = `Analyst note: ${cleanNote}`;
  const budget = ASSIST_CONTEXT_MAX_LEN - noteBlock.length - 2;
  if (budget <= 0) return noteBlock.slice(0, ASSIST_CONTEXT_MAX_LEN);
  return `${cleanPost.slice(0, budget)}\n\n${noteBlock}`;
}

export function formatQuotaResetUtc(iso: string | null | undefined): string {
  if (!iso) return "00:00 UTC";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "00:00 UTC";
  const hh = String(parsed.getUTCHours()).padStart(2, "0");
  const mm = String(parsed.getUTCMinutes()).padStart(2, "0");
  return `${hh}:${mm} UTC`;
}

export function assistQuotaRemaining(
  quota: AssistQuotaRead | null | undefined,
  mode: AssistMode,
): number {
  if (!quota) return 0;
  if (mode === "prove") return Math.max(0, quota.prove_limit - quota.prove_used);
  return Math.max(0, quota.geolocate_limit - quota.geolocate_used);
}

const STAGE_INDEX_PATTERNS: Array<{ pattern: RegExp; index: number }> = [
  { pattern: /(prepare|ingest|download|extract|init|queue)/i, index: 0 },
  {
    pattern:
      /(inspect|frame|feature|analy|clue|ocr|vision|search|candidate|retriev|query|scan|area|verif|match|confirm|score|rank|check)/i,
    index: 1,
  },
  { pattern: /(prov|proof|render|figure)/i, index: 2 },
  { pattern: /(packag|export|final)/i, index: 3 },
];

/** Map provider stage string or 0..1 progress onto the four live progress steps. */
export function assistActiveStepIndex(
  stage: string | null | undefined,
  status: AssistStatus,
  progress?: number | null,
): number {
  if (status === "succeeded") return ASSIST_PROGRESS_STEP_COUNT;
  if (status === "queued") return 0;
  if (stage) {
    const matched = STAGE_INDEX_PATTERNS.find(({ pattern }) => pattern.test(stage));
    if (matched) return matched.index;
  }
  if (typeof progress === "number" && Number.isFinite(progress)) {
    const clamped = Math.max(0, Math.min(0.999, progress));
    return Math.min(
      ASSIST_PROGRESS_STEP_COUNT - 1,
      Math.floor(clamped * ASSIST_PROGRESS_STEP_COUNT),
    );
  }
  return 1;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SOURCE_PATH_RE = /\/sources\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:\/|$|\?|#)/i;

/** Parse a bare Vidit source UUID or a `/sources/<uuid>` URL into the source UUID. */
export function parseViditSourceId(input: string): string | null {
  const trimmed = input.trim();
  if (!trimmed) return null;
  if (UUID_RE.test(trimmed)) return trimmed.toLowerCase();
  const match = SOURCE_PATH_RE.exec(trimmed);
  return match ? match[1].toLowerCase() : null;
}

const ASSIST_ERROR_MESSAGES: Partial<Record<ErrorCode, string>> = {
  assist_quota_exceeded: "You have reached your daily limit for this mode. Quota resets at 00:00 UTC.",
  assist_not_configured: "Geolocation assist is not enabled on this instance.",
  assist_provider_error: "The geolocation assist service is temporarily unavailable. Try again shortly.",
  assist_invalid_input: "Check your source and location settings and try again.",
  assist_result_unavailable: "No downloadable result archive is available for this run.",
};

export function assistErrorMessage(err: unknown): string | undefined {
  if (!(err instanceof ApiError) || !err.code) return undefined;
  if (
    (err.code === "assist_quota_exceeded" || err.code === "assist_invalid_input") &&
    err.message.trim()
  ) {
    return err.message.trim();
  }
  return ASSIST_ERROR_MESSAGES[err.code];
}

export function detectAssistShots(
  payload: AssistShotsRequest,
  options?: { signal?: AbortSignal },
): Promise<AssistShotsRead> {
  return apiFetch<AssistShotsRead>(assistShotsPath(), {
    method: "POST",
    body: JSON.stringify(payload),
    signal: options?.signal,
  });
}

export function createAssistRun(
  payload: AssistRunCreate,
  osaFile?: File | null,
): Promise<AssistRunRead> {
  if (payload.source_kind === "osa" || osaFile) {
    const form = new FormData();
    form.append("request", JSON.stringify(payload));
    if (osaFile) {
      form.append("file", osaFile);
    }
    return apiFetch<AssistRunRead>(assistRunsPath(), {
      method: "POST",
      body: form,
    });
  }
  return apiFetch<AssistRunRead>(assistRunsPath(), {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function cancelAssistRun(id: string): Promise<AssistRunRead> {
  return apiFetch<AssistRunRead>(assistRunPath(id), { method: "DELETE" });
}

export function createAssistRunDraft(id: string): Promise<AssistDraftCreateRead> {
  return apiFetch<AssistDraftCreateRead>(assistRunDraftPath(id), { method: "POST" });
}

export async function fetchAssistRunOsaFile(id: string): Promise<File> {
  const res = await apiSend(assistRunOsaPath(id));
  const filename =
    parseContentDispositionFilename(res.headers.get("Content-Disposition")) ??
    `assist-${id}.osa.zip`;
  const blob = await res.blob();
  return new File([blob], filename, { type: blob.type || "application/zip" });
}

export async function downloadAssistRunOsa(id: string): Promise<string> {
  const file = await fetchAssistRunOsaFile(id);
  triggerBlobDownload(file, file.name);
  return file.name;
}

/** Download the run's OSA package, parse it, stage media into a draft, and save the Submit handoff. */
export async function handoffAssistRunToSubmit(
  runId: string,
  options: { conflicts: Conflict[]; tags: Tag[] },
): Promise<SubmitHandoff> {
  const file = await fetchAssistRunOsaFile(runId);
  const pkg = await parseOsaFile(file, options.conflicts);
  try {
    const handoff =
      pkg.events.length > 0
        ? await stageOsaEventToDraft(matchEventConflicts(pkg.events[0], options.conflicts), {
            fileName: file.name,
            tags: options.tags,
          })
        : await stageOsaSourcesToDraft(pkg.sources, {
            fileName: file.name,
            tags: options.tags,
          });
    setSubmitHandoff(handoff);
    return handoff;
  } finally {
    pkg.revoke();
  }
}
