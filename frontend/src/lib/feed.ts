import type { paths } from "./api-types";
import { EMPTY_FILTERS, isStatus, scopeState, type FilterState, type PageUrl } from "./filters";
import { appendEventFilterParams, readEventFilterParams, readShowPick } from "./search";

export type FeedItem =
  paths["/api/v1/feed"]["get"]["responses"][200]["content"]["application/json"][number];

/** Status-only links keep their original events-only meaning. */
function feedQuery(state: FilterState): URLSearchParams {
  const params = new URLSearchParams({ scope: state.following ? "following" : "all" });
  if (state.show.includes("assist")) {
    if (state.show.some(isStatus)) params.append("type", "event");
    params.append("type", "assist");
  }
  appendEventFilterParams(params, state);
  return params;
}

export const FEED_PAGE: PageUrl<FilterState> = {
  path: "/feed",
  read: (params) => {
    const types = params.getAll("type");
    const show = !types.length || types.includes("event") ? readShowPick(params).filter(isStatus) : [];
    if (types.includes("assist")) show.push("assist");
    return scopeState("feed", {
      ...EMPTY_FILTERS,
      ...readEventFilterParams(params),
      show,
      following: params.get("scope") === "following",
    });
  },
  write: (state) => {
    const params = feedQuery(state);
    if (!state.following) params.delete("scope");
    return params;
  },
};

/** One page of `GET /feed`. */
export function feedPath(state: FilterState, cursor: string | null): string {
  const params = feedQuery(state);
  if (cursor) params.set("cursor", cursor);
  return `/feed?${params}`;
}

/** `GET /feed/dates` for the same filters. */
export const feedDatesPath = (state: FilterState): string => `/feed/dates?${feedQuery(state)}`;
