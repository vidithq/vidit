import type { AssistRunCreate, AssistShotRead } from "@/lib/assist";
import {
  ASSIST_MAX_CLIP_RANGES,
  ASSIST_MAX_MEDIA,
  ASSIST_MAX_VIDEO_DURATION_S,
  ASSIST_MIN_CLIP_DURATION_S,
} from "@/lib/api-constants";
import { safeHostname } from "@/lib/format";
import type { Upload } from "@/lib/sources";
import type { ClipChoice, Detection } from "./AssistClipPreview";
import type { Range } from "./ClipEditor";
import type { DisplayMedia } from "@/lib/mediaUrls";

export interface AssistReusedRunMedia {
  runId: string;
  label: string;
  preview: DisplayMedia | null;
  mediaCount: number;
  mediaIndex?: number | null;
  sourceUrl?: string | null;
  videoUrl?: string | null;
  duration: number;
  ranges: Range[];
  status: Detection;
  shots: AssistShotRead[];
  detectionError?: string;
  unplayable?: boolean;
}

export function normalizeClipRanges(ranges: Range[], duration: number): Range[] {
  if (duration > 0 && ranges.length === 1 && ranges[0][0] <= 0.05 && ranges[0][1] >= duration - 0.05) {
    return [];
  }
  return ranges;
}

type VideoState = {
  duration: number;
  ranges: Range[];
  status: Detection;
  shots: AssistShotRead[];
  unplayable?: boolean;
};

const MIN_CLIP_MS = Math.round(ASSIST_MIN_CLIP_DURATION_S * 1000);

function clipBoundsInvalid(ranges: Range[], duration: number): boolean {
  let prevEnd: number | null = null;
  for (const [start, end] of ranges) {
    if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0) return true;
    if (Math.round((end - start) * 1000) < MIN_CLIP_MS) return true;
    if (prevEnd !== null && start < prevEnd - 1e-3) return true;
    if (duration > 0 && (start >= duration || end > duration + 0.5)) return true;
    prevEnd = end;
  }
  return false;
}

function totalClipDuration(ranges: Range[]): number {
  return ranges.reduce((sum, [start, end]) => sum + Math.max(0, end - start), 0);
}

/** Inline explanation when a video or its clip selection exceeds backend limits. */
export function videoLimitError(video: VideoState): string | null {
  if ((video.unplayable && video.status === "failed") || video.status === "rejected") return null;
  if (video.duration > ASSIST_MAX_VIDEO_DURATION_S) {
    const mins = Math.round(ASSIST_MAX_VIDEO_DURATION_S / 60);
    return `Videos can be at most ${mins} minutes long. Remove this video or capture a frame instead.`;
  }
  if (video.ranges.length > ASSIST_MAX_CLIP_RANGES) {
    return `Keep up to ${ASSIST_MAX_CLIP_RANGES} separate clips. Adjacent shots count as one clip.`;
  }
  if (video.ranges.length > 0 && clipBoundsInvalid(video.ranges, video.duration)) {
    return `Each clip must be at least ${ASSIST_MIN_CLIP_DURATION_S} s and within the video duration.`;
  }
  if (video.ranges.length > 0 && totalClipDuration(video.ranges) > ASSIST_MAX_VIDEO_DURATION_S) {
    const mins = Math.round(ASSIST_MAX_VIDEO_DURATION_S / 60);
    return `Selected clips cannot exceed ${mins} minutes in total.`;
  }
  return null;
}

function inspectVideo(video: VideoState, requireSingleShotSelection: boolean): string | null {
  if (video.status === "rejected") return "Unsupported video";
  if (video.unplayable && video.status === "failed") return "Unplayable video";
  if (video.duration > ASSIST_MAX_VIDEO_DURATION_S) return "Video too long";
  if (video.status === "loading") return "Shot detection";
  if (
    video.status === "ready" &&
    (requireSingleShotSelection || video.shots.length > 1) &&
    !video.ranges.length
  ) {
    return "Select shots or edit clips";
  }
  if (video.ranges.length > ASSIST_MAX_CLIP_RANGES) return "Too many clips";
  if (video.ranges.length > 0 && clipBoundsInvalid(video.ranges, video.duration)) {
    return "Invalid clips";
  }
  if (video.ranges.length > 0 && totalClipDuration(video.ranges) > ASSIST_MAX_VIDEO_DURATION_S) {
    return "Clips too long";
  }
  return null;
}

type FileInfo = {
  id: string;
  name: string;
  src: string;
  /** The post the file was imported from. */
  source: string;
  sha256: string;
};
export type Film = FileInfo &
  ClipChoice & {
    kind: "video";
    status: Detection;
    shots: AssistShotRead[];
    detectionError?: string;
    unplayable?: boolean;
  };
export type Asset = (FileInfo & { kind: "image" }) | Film;

export interface AssistSourceValue {
  /** The link typed before the first import. */
  link: string;
  items: Asset[];
  current?: string;
  reusedRun?: AssistReusedRunMedia;
}

export function emptyAssistSource(link = ""): AssistSourceValue {
  return { link, items: [] };
}

export function asset(upload: Upload, source: string): Asset {
  const name =
    upload.original_filename || safeHostname(source) || (upload.kind === "video" ? "Video" : "Photo");
  const file = { id: upload.id, src: upload.storage_url, sha256: upload.sha256, name, source };
  return upload.kind === "video"
    ? { ...file, kind: "video", duration: 0, shots: [], ranges: [], status: "loading" }
    : { ...file, kind: "image" };
}

/** The files by post, in import order. */
export function sourceGroups(value: AssistSourceValue) {
  return [...new Set(value.items.map((item) => item.source))].map((link) => ({
    link,
    items: value.items.filter((item) => item.source === link),
  }));
}

export function inspect(value: AssistSourceValue) {
  const videos = value.items.filter((v): v is Film => v.kind === "video");
  const photos = value.items.filter((v) => v.kind === "image");
  const video = videos.find((v) => v.id === value.current) ?? videos[0];
  const reusedHasVideo = !!value.reusedRun?.videoUrl;
  const included = reusedHasVideo
    ? photos
    : value.items.filter((item) => item.kind === "image" || item === video);
  let missing: string | null = null;
  if (!value.reusedRun) {
    if (!included.length) missing = "Source media";
    else if (included.length > ASSIST_MAX_MEDIA) missing = "Too many files";
    if (video) missing = inspectVideo(video, true) ?? missing;
  } else {
    const rr = value.reusedRun;
    if (rr.mediaCount + included.length > ASSIST_MAX_MEDIA) missing = "Too many files";
    if (reusedHasVideo) {
      missing = inspectVideo(rr, false) ?? missing;
    } else if (video) {
      missing = inspectVideo(video, true) ?? missing;
    }
  }
  return { videos, video, photos, included, missing };
}

export function assistInput(value: AssistSourceValue) {
  if (value.reusedRun) {
    const rr = value.reusedRun;
    const { video, included } = inspect(value);
    const reusedHasVideo = !!rr.videoUrl;
    const activeRanges = reusedHasVideo ? rr.ranges : (video?.ranges ?? []);
    const activeDuration = reusedHasVideo ? rr.duration : (video?.duration ?? 0);
    const normalized = normalizeClipRanges(activeRanges, activeDuration);
    return {
      upload_id: null,
      additional_upload_ids: included.map((item) => item.id),
      retry_from_run_id: rr.runId,
      retry_media_index: rr.mediaIndex ?? null,
      clip_ranges: normalized.length ? normalized.map(([start_s, end_s]) => ({ start_s, end_s })) : null,
    } satisfies Omit<AssistRunCreate, "mode" | "target" | "context" | "search_area" | "title">;
  }
  const { video, included } = inspect(value);
  const [first, ...rest] = included;
  const normalized = video ? normalizeClipRanges(video.ranges, video.duration) : [];
  return {
    upload_id: first?.id ?? null,
    additional_upload_ids: rest.map((item) => item.id),
    retry_from_run_id: null,
    retry_media_index: null,
    clip_ranges: normalized.length ? normalized.map(([start_s, end_s]) => ({ start_s, end_s })) : null,
  } satisfies Omit<AssistRunCreate, "mode" | "target" | "context" | "search_area" | "title">;
}

export async function captureFrame(el: HTMLVideoElement): Promise<File> {
  const canvas = document.createElement("canvas");
  canvas.width = el.videoWidth;
  canvas.height = el.videoHeight;
  canvas.getContext("2d")?.drawImage(el, 0, 0);
  const ms = Math.round(el.currentTime * 1000);
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (!blob) return reject(new Error("The current frame could not be read."));
        resolve(new File([blob], "Frame-" + ms + ".jpg", { type: "image/jpeg", lastModified: ms }));
      },
      "image/jpeg",
      0.94,
    );
  });
}
