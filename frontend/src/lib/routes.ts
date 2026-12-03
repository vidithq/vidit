export function eventHref(id: string): string {
  return `/events/${encodeURIComponent(id)}`;
}

/** A request's page: a `requested` row reads at `/requests/{id}`, not `/events/{id}`. */
export function requestHref(id: string): string {
  return `/requests/${encodeURIComponent(id)}`;
}

/** The edit form of an event, a request or a detection. */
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

/** Optional entry intent on `/submit?mode=single` to start with geolocation fields folded. */
export type SubmitIntent = "request";

/** One entry path of `/submit`; without a mode, the chooser. */
export function submitHref(mode?: SubmitMode, intent?: SubmitIntent): string {
  if (!mode) return "/submit";
  return intent ? `/submit?mode=${mode}&intent=${intent}` : `/submit?mode=${mode}`;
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
