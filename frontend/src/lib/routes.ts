export function eventHref(id: string): string {
  return `/events/${encodeURIComponent(id)}`;
}

/** The edit form of an event or a detection. */
export function eventEditHref(id: string): string {
  return `${eventHref(id)}/edit`;
}

export function profileHref(username: string): string {
  return `/profile/${encodeURIComponent(username)}`;
}

/** The drafts review workspace for an analyst; `id` focuses one draft in the queue. */
export function draftsHref(username: string, id?: string): string {
  const base = `${profileHref(username)}/drafts`;
  return id ? `${base}?id=${encodeURIComponent(id)}` : base;
}

/** The `/submit` entry paths, each kept in the `mode` query so a reload or Back returns to it. */
export type SubmitMode = "single" | "xpost" | "bulk" | "osa";

/** One entry path of `/submit`; without a mode, the chooser. */
export function submitHref(mode?: SubmitMode): string {
  if (!mode) return "/submit";
  return `/submit?mode=${mode}`;
}

export const NEW_SOURCE_HREF = "/sources/new";

export function sourceHref(id: string): string {
  return `/sources/${encodeURIComponent(id)}`;
}

export function sourceEditHref(id: string): string {
  return `${sourceHref(id)}/edit`;
}

export function sourceHistoryHref(id: string): string {
  return `${sourceHref(id)}/history`;
}

export interface AssistPrefillParams {
  mode?: "geolocate" | "prove";
  lat?: number;
  lng?: number;
  radiusM?: number;
  sourceUrl?: string | null;
  fromRun?: string | null;
  clipStart?: number;
  clipEnd?: number;
  mediaIndex?: number;
  clearArea?: boolean;
}

/** The geolocation assist creation workspace, with optional query params to prefill a retry. */
export function assistHref(params?: AssistPrefillParams): string {
  if (!params) return "/assist";
  const qs = new URLSearchParams();
  if (params.mode) qs.set("mode", params.mode);
  if (params.lat !== undefined && Number.isFinite(params.lat)) qs.set("lat", String(params.lat));
  if (params.lng !== undefined && Number.isFinite(params.lng)) qs.set("lng", String(params.lng));
  if (params.radiusM !== undefined && Number.isFinite(params.radiusM)) {
    qs.set("radius_m", String(Math.round(params.radiusM)));
  }
  if (params.sourceUrl) qs.set("source_url", params.sourceUrl);
  if (params.fromRun) qs.set("from_run", params.fromRun);
  if (
    params.clipStart !== undefined &&
    params.clipEnd !== undefined &&
    Number.isFinite(params.clipStart) &&
    Number.isFinite(params.clipEnd) &&
    params.clipStart >= 0 &&
    params.clipEnd > params.clipStart
  ) {
    qs.set("clip_start", String(Math.round(params.clipStart * 1000) / 1000));
    qs.set("clip_end", String(Math.round(params.clipEnd * 1000) / 1000));
  }
  if (
    params.mediaIndex !== undefined &&
    Number.isInteger(params.mediaIndex) &&
    params.mediaIndex >= 0
  ) {
    qs.set("media_index", String(params.mediaIndex));
  }
  if (params.clearArea) qs.set("clear_area", "1");
  const query = qs.toString();
  return query ? `/assist?${query}` : "/assist";
}

/** Public detail page for one geolocation assist run. */
export function assistRunHref(
  id: string,
  options?: { reused?: boolean; relatedRunId?: string | null; relatedDiffs?: readonly string[] },
): string {
  const base = `/assist/${encodeURIComponent(id)}`;
  const qs = new URLSearchParams();
  if (options?.reused) qs.set("reused", "1");
  if (options?.relatedRunId) {
    qs.set("related", options.relatedRunId);
    if (options.relatedDiffs?.length) qs.set("diff", options.relatedDiffs.join(","));
  }
  const query = qs.toString();
  return query ? `${base}?${query}` : base;
}

/** Canonical paths for signed-in guides (`/guide/*`) and public reference guides. */
export const GUIDE_ROUTES = {
  hub: "/guide",
  tour: "/guide/tour",
  submit: "/guide/submit",
  assist: "/guide/assist",
  records: "/guide/records",
  methodology: "/methodology",
  import: "/import",
  bot: "/bot",
} as const;
