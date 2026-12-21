import type { Media } from "@/types";
import { getRuntimeConfig } from "./runtimeConfig";

/**
 * Resolve display-derivative URLs from a Media row's original `storage_url`.
 *
 * The backend (`services/storage.py`) writes sibling objects for a source image:
 *   uploads/<geo>/abc.jpg        original (post EXIF-strip)
 *   uploads/<geo>/abc_hero.jpg   max-dim 1280 px, JPEG q80
 *   uploads/<geo>/abc_thumb.jpg  max-dim 400 px, JPEG q80
 * The naming mirrors `storage.derivative_key`; change both.
 *
 * Only a source image carries the siblings: a proof image (`role: "proof"`) has an original only,
 * and rewriting its url to `_thumb` addresses an object never written, so the CDN answers 403.
 * Videos have no derivatives either.
 */
interface MediaUrlBundle {
  original: string;
  hero: string;
  thumbnail: string;
}

function mediaUrls(storage_url: string): MediaUrlBundle {
  // Find the extension dot in the path only: `lastIndexOf(".")` over the whole URL hits the
  // domain dot on extensionless paths. Bounding at `?` / `#` keeps queries and fragments out
  // of the stem.
  const queryIdx = storage_url.search(/[?#]/);
  const pathEnd = queryIdx === -1 ? storage_url.length : queryIdx;
  const lastSlash = storage_url.lastIndexOf("/", pathEnd - 1);
  const dotIdx = storage_url.lastIndexOf(".", pathEnd - 1);
  const sameAsOriginal: MediaUrlBundle = {
    original: storage_url,
    hero: storage_url,
    thumbnail: storage_url,
  };
  if (dotIdx === -1 || dotIdx <= lastSlash) {
    // No extension: can't build sibling keys, so every variant is the original.
    return sameAsOriginal;
  }
  // Already a derivative: re-applying the suffix would yield `_hero_hero.jpg`.
  const stem = storage_url.slice(0, dotIdx);
  if (stem.endsWith("_hero") || stem.endsWith("_thumb")) {
    return sameAsOriginal;
  }
  const suffix = storage_url.slice(pathEnd); // empty unless ?query or #fragment
  return {
    original: storage_url,
    hero: `${stem}_hero.jpg${suffix}`,
    thumbnail: `${stem}_thumb.jpg${suffix}`,
  };
}

/** The clip URL with a media fragment (`#t=0.1`) so an unplayed video paints its first frame
 *  instead of black. Stored clips have no poster derivative, so this stands in; the one home
 *  of the fragment for every video still. Pair with `preload="metadata"`. A URL that already
 *  has a fragment keeps it. */
export function posterFrameUrl(src: string): string {
  return src.includes("#") ? src : `${src}#t=0.1`;
}

/** Metadata-only loads can leave a clip unpainted until an explicit seek. */
export function seekPosterFrame({ currentTarget: video }: { currentTarget: HTMLVideoElement }) {
  if (video.duration > 0) video.currentTime = Math.min(1, video.duration / 2);
}

/** Pick the URL for a Media row at the desired size. Videos, proof images, and standalone images
 *  marked `hasDerivatives: false` fall back to the original (no derivatives). Use instead of raw
 *  `storage_url`. */
export type DisplayMedia = Pick<Media, "storage_url" | "kind" | "role"> & {
  hasDerivatives?: boolean;
};

export function displayUrlsFor(media: DisplayMedia): MediaUrlBundle {
  if (
    media.kind !== "image" ||
    media.role === "proof" ||
    media.hasDerivatives === false ||
    media.storage_url.startsWith("blob:") ||
    media.storage_url.startsWith("data:")
  ) {
    return {
      original: media.storage_url,
      hero: media.storage_url,
      thumbnail: media.storage_url,
    };
  }
  return mediaUrls(media.storage_url);
}

/** Configured bare media hostnames (lowercase, deduplicated) allowlisted by
 *  `NEXT_PUBLIC_MEDIA_HOST` and optional `NEXT_PUBLIC_LEGACY_MEDIA_HOST`. */
export function allowedMediaHosts(): string[] {
  const hosts = new Set<string>();
  const config = getRuntimeConfig();
  const primary = config.mediaHost.toLowerCase();
  const legacy = config.legacyMediaHost.toLowerCase();
  if (primary) hosts.add(primary);
  if (legacy) hosts.add(legacy);
  return [...hosts];
}
