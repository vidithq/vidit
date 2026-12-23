import type { BrowserContext, Page, Route } from "@playwright/test";

import { CSRF_COOKIE } from "@/lib/auth";

import {
  API_BASE_URL,
  APP_ORIGIN,
  BASEMAP_URL_PATTERN,
  MEDIA_ORIGIN,
} from "./environment";
import {
  ANALYST_PROFILE,
  ANALYST_STATS,
  COLLECTED_EVENT,
  CASE,
  CASE_ID,
  CONFLICTS,
  DATE_HISTOGRAM,
  SUGGESTED_TAGS,
  TAGS,
  UPLOAD,
  DEFAULT_PREFERENCES,
  EMPTY_DRAFTS,
  EMPTY_SEARCH,
  EVENT,
  EVENT_APPROVALS,
  EVENT_ID,
  FEED_ITEMS,
  NO_UNREAD,
  NOTIFICATION_FEED,
  ONE_PIXEL_PNG,
  FEED_EVENT,
  SECOND_COLLECTED_EVENT,
  SIGNED_IN_USER,
  SITE,
  SITE_ID,
  SEARCH_SECTIONS,
} from "./fixtures";

/**
 * The suite runs with no backend and no database. Every request the bundle
 * makes to `NEXT_PUBLIC_API_URL` is answered here instead, so a spec measures
 * layout against a fixed page rather than against whatever a live catalogue
 * happens to hold.
 */

/** Value the cookie carries. Nothing validates it: the mock is the backend. */
const CSRF_TOKEN = "e2e-csrf-token";

/**
 * Path inside the API base that each fixture answers, matched against the
 * pathname with the query dropped. The four golden paths reach every entry.
 */
const ROUTES: [RegExp, unknown][] = [
  [/^\/auth\/me$/, SIGNED_IN_USER],
  [/^\/auth\/login$/, SIGNED_IN_USER],
  [/^\/auth\/tokens$/, { items: [] }],
  [/^\/assist\/config$/, { enabled: false, modes: [], quota: null }],
  [/^\/assist\/runs$/, []],
  [/^\/assist\/shots$/, { duration_s: 0, shots: [] }],
  [
    /^\/admin\/overview$/,
    {
      window_days: 30,
      total_users: 0,
      active_users: 0,
      new_users: 0,
      prev_new_users: 0,
      total_geolocated_events: 0,
      period_geolocated_events: 0,
      prev_period_geolocated_events: 0,
      total_draft_events: 0,
      period_draft_events: 0,
      prev_period_draft_events: 0,
      period_closed_drafts: 0,
      total_cases: 0,
      period_cases: 0,
      total_sites: 0,
      period_sites: 0,
      total_sources: 0,
      period_sources: 0,
      prev_period_sources: 0,
      draft_sources: 0,
      total_approvals: 0,
      period_approvals: 0,
      prev_period_approvals: 0,
      period_bot_mentions: 0,
      prev_period_bot_mentions: 0,
      period_bot_events_created: 0,
      period_bot_unique_analysts: 0,
      open_reports: 0,
      total_reports: 0,
      active_invite_codes: 0,
      redeemed_invite_codes: 0,
      analysts_with_geolocations: 0,
      daily_activity: [],
      events_by_origin: [],
      bot_outcomes: [],
      top_bot_analysts: [],
      sources_by_capture_device: [],
      pipelines: {
        x_bot_queued: 0,
        x_bot_done_window: 0,
        x_bot_failed_window: 0,
        x_bot_last_polled_at: null,
        bluesky_bot_queued: 0,
        bluesky_bot_done_window: 0,
        bluesky_bot_failed_window: 0,
        bluesky_bot_last_polled_at: null,
        archive_imports_active: 0,
        archive_imports_done_window: 0,
        archive_imports_failed_window: 0,
      },
      detection_stats: {
        machine_rejected: 0,
        machine_total: 0,
        pending: 0,
        pending_missing_proof_image: 0,
        pending_missing_source_media: 0,
        pending_missing_source_url: 0,
        reject_rate: 0,
      },
    },
  ],
  [/^\/admin\/assist-runs$/, []],
  [/^\/admin\/audit-log$/, []],
  [
    /^\/admin\/assist-stats$/,
    {
      enabled: false,
      allowed_usernames: [],
      daily_geolocate_limit: 2,
      daily_prove_limit: 5,
      monthly_budget_usd: 300,
      budget_exhausted: false,
      active_runs: 0,
      today_geolocate_runs: 0,
      today_prove_runs: 0,
      today_spend_usd: 0,
      month_total_runs: 0,
      month_geolocate_runs: 0,
      month_prove_runs: 0,
      month_place_runs: 0,
      month_area_runs: 0,
      month_none_runs: 0,
      month_failed_runs: 0,
      month_cancelled_runs: 0,
      month_spend_usd: 0,
      month_avg_cost_usd: null,
      month_projected_spend_usd: 0,
      window_days: 30,
      period_total_runs: 0,
      period_geolocate_runs: 0,
      period_prove_runs: 0,
      period_place_runs: 0,
      period_area_runs: 0,
      period_none_runs: 0,
      period_failed_runs: 0,
      period_cancelled_runs: 0,
      period_published_runs: 0,
      period_spend_usd: 0,
      period_avg_cost_usd: null,
      period_cost_per_place_usd: null,
      period_place_avg_cost_usd: null,
      period_avg_duration_s: null,
      period_median_duration_s: null,
      period_p90_duration_s: null,
      period_place_rate: null,
      period_failure_rate: null,
      prev_period_total_runs: 0,
      prev_period_spend_usd: 0,
      prev_period_avg_cost_usd: null,
      prev_period_cost_per_place_usd: null,
      prev_period_median_duration_s: null,
      prev_period_place_rate: null,
      prev_period_failure_rate: null,
      daily_series: [],
      top_analysts: [],
      by_source_kind: [],
      top_errors: [],
      recent_runs: [],
    },
  ],
  [/^\/events\/drafts$/, EMPTY_DRAFTS],
  [/^\/users\/me\/preferences$/, DEFAULT_PREFERENCES],
  [
    /^\/users\/me\/invite-codes$/,
    {
      items: [],
      minting_enabled: false,
      daily_limit: 0,
      minted_today: 0,
      resets_at: "2026-11-29T00:00:00Z",
    },
  ],
  [/^\/notifications\/unread-count$/, NO_UNREAD],
  [/^\/notifications$/, NOTIFICATION_FEED],
  // The event list's first page. Every pattern here anchors on the whole
  // path, so the bare list, the detection queue above and the event by id
  // below stay distinct.
  [/^\/events$/, [FEED_EVENT]],
  [/^\/events\/points$/, []],
  // The map's point snapshot: no event, so the map shows no pin.
  [
    /^\/events\/points\/columns$/,
    { version: "empty", lat: [], lng: [], occurred_date: [], added_date: [], draft: [] },
  ],
  [/^\/events\/points\/ids$/, { version: "empty", ids: [] }],
  [/^\/feed$/, FEED_ITEMS],
  [/^\/search$/, EMPTY_SEARCH],
  [/^\/search\/authors$/, { authors: [] }],
  [/^\/search\/sections$/, SEARCH_SECTIONS],
  // The timelines of search and the feed.
  [/^\/(search|feed)\/dates$/, DATE_HISTOGRAM],
  [/^\/events\/possible-duplicates$/, []],
  [/^\/tags$/, TAGS],
  [/^\/tags\/suggested$/, SUGGESTED_TAGS],
  [/^\/uploads$/, [UPLOAD]],
  [/^\/conflicts$/, CONFLICTS],
  [/^\/conflicts\/suggested$/, []],
  [new RegExp(`^/events/${EVENT_ID}$`), EVENT],
  [/^\/events\/[^/]+\/close-preview$/, { unused_sources: [], kept_sources: [] }],
  [
    new RegExp(`^/events/${EVENT_ID}/approvals$`),
    {
      items: EVENT_APPROVALS,
      viewer_can_approve: false,
      viewer_can_request_approval: false,
    },
  ],
  // The event's site links: none, so the page shows no Sites block.
  [new RegExp(`^/events/${EVENT_ID}/site-links$`), []],
  // The owner's pending invitations and open approval requests on the shared event.
  [new RegExp(`^/events/${EVENT_ID}/geolocator-invites$`), []],
  [new RegExp(`^/events/${EVENT_ID}/approval-requests$`), []],
  // The case page: its header, then the one page of items the map and
  // the list both read.
  [new RegExp(`^/cases/${CASE_ID}$`), CASE],
  [
    new RegExp(`^/cases/${CASE_ID}/events$`),
    [COLLECTED_EVENT, SECOND_COLLECTED_EVENT],
  ],
  // The site page, map sites overlay, suggestions and its forms: the site, which the signed-in
  // analyst owns. The imagery provider check answers no provider.
  [/^\/sites$/, []],
  [/^\/sites\/suggestions$/, []],
  [new RegExp(`^/sites/${SITE_ID}$`), SITE],
  [/^\/sources$/, { items: [], total: 0 }],
  [/^\/sources\/check$/, { links: [], warnings: [] }],
  [/^\/sources\/probe$/, { matches: [] }],
  // The analyst's profile: its header and Insights figures.
  [new RegExp(`^/users/${SIGNED_IN_USER.username}$`), ANALYST_PROFILE],
  [new RegExp(`^/users/${SIGNED_IN_USER.username}/stats$`), ANALYST_STATS],
  // The profile's Cases grid and Sources list, which the signed-in analyst owns.
  [
    new RegExp(`^/users/${SIGNED_IN_USER.username}/cases$`),
    [CASE],
  ],
  [
    new RegExp(`^/users/${SIGNED_IN_USER.username}/sources$`),
    [],
  ],
];

/** The prefix `lib/api.ts` puts in front of every path it requests. */
const API_PATH_PREFIX = new URL(API_BASE_URL).pathname;

function bodyFor(method: string, path: string): unknown {
  for (const [pattern, body] of ROUTES) {
    if (pattern.test(path)) return body;
  }
  throw new Error(`mockApi: no fixture for ${method} ${path}`);
}

async function fulfilApiRequest(route: Route): Promise<void> {
  const request = route.request();
  const path = new URL(request.url()).pathname.replace(
    API_PATH_PREFIX,
    "",
  );
  await route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(bodyFor(request.method(), path)),
  });
}

function servePng(route: Route): Promise<void> {
  return route.fulfill({
    status: 200,
    contentType: "image/png",
    body: ONE_PIXEL_PNG,
  });
}

/**
 * Intercept the backend, the basemap and the media fixture on `page`.
 *
 * Register it before the first navigation: `AuthContext` fires `/auth/me` as
 * the app boots, so a route installed afterwards misses it.
 */
export async function mockApi(page: Page): Promise<void> {
  await page.route(`${API_BASE_URL}/**`, fulfilApiRequest);
  await page.route(BASEMAP_URL_PATTERN, (route) => route.abort());
  // The media fixture, the `_hero` / `_thumb` siblings `lib/mediaUrls.ts`
  // derives from it, and the optimizer route `next/image` rewrites them to.
  await page.route(`${MEDIA_ORIGIN}/**`, servePng);
  await page.route(`${APP_ORIGIN}/_next/image**`, servePng);
}

/**
 * Give the context the session cookie `proxy.ts` gates the private paths on.
 * The middleware only checks that it is there, and `/auth/me` above answers
 * with the user the app then renders, so the two agree on "signed in".
 */
export async function grantSession(context: BrowserContext): Promise<void> {
  await context.addCookies([
    { name: CSRF_COOKIE, value: CSRF_TOKEN, url: APP_ORIGIN },
  ]);
}

/**
 * Answer one API path with `body` instead of its fixture, for a spec that needs another shape of
 * the same row (a site admin, an event with more sources). Register it after `mockApi`: the route
 * registered last is tried first.
 */
export async function answerWith(page: Page, path: string, body: unknown): Promise<void> {
  const target = new URL(`${API_BASE_URL}${path}`);
  // Matched on the origin and path, so a query string does not slip past the override.
  const matches = (url: URL) => url.origin === target.origin && url.pathname === target.pathname;
  await page.route(matches, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }),
  );
}
