import type { components } from "./api-types";

export type ClipRange = components["schemas"]["ClipRange"];
export type ClipTuple = [number, number];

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

function formatClipTimecode(seconds: number): string {
  const tenths = Math.round(seconds * 10);
  return `${formatTimecode(Math.floor(tenths / 10))}.${tenths % 10}`;
}

export function formatClip(clip: ClipRange): string {
  return `${formatClipTimecode(clip.start_s)} -> ${formatClipTimecode(clip.end_s)}`;
}

export function clipsEqual(
  a: readonly ClipRange[] | null | undefined,
  b: readonly ClipRange[] | null | undefined,
): boolean {
  const left = a && a.length > 0 ? a : null;
  const right = b && b.length > 0 ? b : null;
  if (left === right) return true;
  if (!left || !right || left.length !== right.length) return false;
  return left.every(
    (clip, index) =>
      Math.round(clip.start_s * 1000) === Math.round(right[index].start_s * 1000) &&
      Math.round(clip.end_s * 1000) === Math.round(right[index].end_s * 1000),
  );
}

export function clipRangesToTuples(clips: readonly ClipRange[]): ClipTuple[] {
  return clips.map((clip) => [clip.start_s, clip.end_s]);
}

export function tuplesToClipRanges(ranges: readonly ClipTuple[], duration?: number): ClipRange[] | null {
  if (ranges.length === 0) return null;
  if (
    duration !== undefined &&
    duration > 0 &&
    ranges.length === 1 &&
    ranges[0][0] <= 0.05 &&
    ranges[0][1] >= duration - 0.05
  ) {
    return null;
  }
  return ranges.map(([start_s, end_s]) => ({
    start_s: Math.round(start_s * 1000) / 1000,
    end_s: Math.round(end_s * 1000) / 1000,
  }));
}

/** Build a CSS linear-gradient highlighting cited clips on the media-chrome time range track. */
export function clipTrackGradient(
  clips: readonly ClipRange[],
  duration: number,
): string | undefined {
  if (!clips.length || !Number.isFinite(duration) || duration <= 0) return undefined;
  const stops: string[] = [];
  let cursor = 0;
  for (const clip of clips) {
    const startPct = Math.max(0, Math.min(100, (clip.start_s * 100) / duration));
    const endPct = Math.max(startPct, Math.min(100, (clip.end_s * 100) / duration));
    stops.push(`rgba(255,255,255,.25) ${cursor}% ${startPct}%`);
    stops.push(`var(--color-orange-400) ${startPct}% ${endPct}%`);
    cursor = endPct;
  }
  stops.push(`rgba(255,255,255,.25) ${cursor}% 100%`);
  return `linear-gradient(to right,${stops.join(",")})`;
}
