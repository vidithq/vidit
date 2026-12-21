import type { AssistRunCreate, AssistShotRead } from "@/lib/assist";
import { ASSIST_MAX_MEDIA, ASSIST_MAX_CLIP_RANGES, SOURCE_URL_MAX_LEN } from "@/lib/api-constants";
import { parseHttp, safeHostname } from "@/lib/format";
import type { SourceDetail, Upload } from "@/lib/sources";
import type { ClipChoice, Detection } from "./AssistClipPreview";
import type { DisplayMedia } from "@/lib/mediaUrls";

export interface AssistReusedRunMedia {
  runId: string;
  kind: "link" | "upload";
  label: string;
  preview: DisplayMedia | null;
  mediaCount: number;
}

type FileInfo = {
  id: string;
  name: string;
  src: string;
  source?: string;
  sha256: string;
  imported?: boolean;
  postedAt?: string | null;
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
  link: string;
  linkOnly?: boolean;
  extraLinks?: string[];
  items: Asset[];
  current?: string;
  matchedSource?: SourceDetail;
  reusedRun?: AssistReusedRunMedia & { postedAt: string | null };
}

export function emptyAssistSource(link = ""): AssistSourceValue {
  return { link, items: [] };
}

export function asset(
  upload: Upload | NonNullable<SourceDetail["media"]>,
  link?: string,
  postedAt?: string | null,
): Asset {
  const name =
    upload.original_filename || (link && safeHostname(link)) || (upload.kind === "video" ? "Video" : "Photo");
  const file = {
    id: upload.id,
    src: upload.storage_url,
    sha256: upload.sha256,
    name,
    imported: !!link,
    postedAt,
  };
  return upload.kind === "video"
    ? { ...file, kind: "video", duration: 0, shots: [], ranges: [], status: "loading" }
    : { ...file, kind: "image" };
}

export function sourceGroups(value: AssistSourceValue) {
  return [undefined, ...(value.extraLinks ?? [])].map((source) => ({
    source,
    link: source ?? value.link,
    items: value.items.filter((item) => item.source === source),
  }));
}

export function validLink(raw: string) {
  const url = parseHttp(raw.trim());
  return url && !url.username && !url.password && url.href.length <= SOURCE_URL_MAX_LEN ? url.href : null;
}

export function inspect(value: AssistSourceValue) {
  const videos = value.items.filter((v): v is Film => v.kind === "video");
  const photos = value.items.filter((v) => v.kind === "image");
  const video = videos.find((v) => v.id === value.current) ?? videos[0];
  const included = value.items.filter((item) => item.kind === "image" || item === video);
  const primary = included[0]?.source ?? value.link;
  const post = included.find((item) => item.imported && (item.source ?? value.link) === primary);
  const kind: AssistRunCreate["source_kind"] = value.matchedSource
    ? "source"
    : (value.reusedRun?.kind ?? (post ? "link" : "upload"));
  const links = sourceGroups(value);
  let missing: string | null = null;
  if (!value.matchedSource && !value.reusedRun) {
    if (!included.length || links.some((group) => !group.items.length)) missing = "Source media";
    else if (included.some((item) => !validLink(item.source ?? value.link))) missing = "Source link";
    else if (included.length > ASSIST_MAX_MEDIA) missing = "Too many files";
  }
  if (video?.status === "loading") missing = "Shot detection";
  else if (video?.status === "ready" && !video.ranges.length) missing = "Select shots or edit clips";
  else if (video && video.ranges.length > ASSIST_MAX_CLIP_RANGES) missing = "Too many clips";
  return { videos, video, photos, included, primary, post, kind, missing };
}

export function assistInput(value: AssistSourceValue) {
  const { video, included, primary, post, kind } = inspect(value);
  const [first, ...rest] = value.matchedSource ? [] : included;
  const urls = Object.fromEntries(
    rest.flatMap((item) => {
      const url = item.source ?? value.link;
      return url === primary ? [] : [[item.id, url]];
    }),
  );
  const full =
    video?.ranges.length === 1 && video.ranges[0][0] === 0 && video.ranges[0][1] === video.duration;
  return {
    source_kind: kind,
    source_url: kind === "source" ? null : primary.trim() || null,
    source_posted_at: post?.postedAt ?? value.reusedRun?.postedAt ?? null,
    upload_id: first?.id ?? null,
    additional_upload_ids: rest.map((item) => item.id),
    ...(Object.keys(urls).length && { additional_upload_urls: urls }),
    source_id: value.matchedSource?.id ?? null,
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
