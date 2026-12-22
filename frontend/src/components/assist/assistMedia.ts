import type { AssistRunCreate, AssistShotRead } from "@/lib/assist";
import { ASSIST_MAX_MEDIA, ASSIST_MAX_CLIP_RANGES } from "@/lib/api-constants";
import { safeHostname } from "@/lib/format";
import type { Upload } from "@/lib/sources";
import type { ClipChoice, Detection } from "./AssistClipPreview";
import type { DisplayMedia } from "@/lib/mediaUrls";

export interface AssistReusedRunMedia {
  runId: string;
  label: string;
  preview: DisplayMedia | null;
  mediaCount: number;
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
  const included = value.items.filter((item) => item.kind === "image" || item === video);
  let missing: string | null = null;
  if (!value.reusedRun) {
    if (!included.length) missing = "Source media";
    else if (included.length > ASSIST_MAX_MEDIA) missing = "Too many files";
  }
  if (video?.status === "loading") missing = "Shot detection";
  else if (video?.status === "ready" && !video.ranges.length) missing = "Select shots or edit clips";
  else if (video && video.ranges.length > ASSIST_MAX_CLIP_RANGES) missing = "Too many clips";
  return { videos, video, photos, included, missing };
}

export function assistInput(value: AssistSourceValue) {
  const { video, included } = inspect(value);
  const [first, ...rest] = included;
  const full =
    video?.ranges.length === 1 && video.ranges[0][0] === 0 && video.ranges[0][1] === video.duration;
  return {
    upload_id: first?.id ?? null,
    additional_upload_ids: rest.map((item) => item.id),
    retry_from_run_id: value.reusedRun?.runId ?? null,
    clip_ranges:
      video?.ranges.length && !full ? video.ranges.map(([start_s, end_s]) => ({ start_s, end_s })) : null,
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
