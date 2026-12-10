import { apiFetch } from "./api";
import { parseHttp } from "./format";
import type { components } from "./api-types";
import type { ExternalLinks, User } from "@/types";
import { SOCIAL_HANDLE_PATTERNS, SOCIAL_PROFILE_HOSTS, USERNAME_PATTERN } from "./api-constants";

/** The username charset, and the `?author=` gate: anything else would 422. */
export const USERNAME_RE = new RegExp(USERNAME_PATTERN);

/** Payload for `PATCH /users/me`. `undefined` omits (preserves the column); `null` or an
 *  empty string clears it (`model_dump(exclude_unset=True)`). `external_links` is replaced
 *  wholesale. */
export type UserProfileUpdate = components["schemas"]["UserUpdate"];

export type FollowListKind = "followers" | "following";

/** One analyst's API path. */
export function userPath(username: string): string {
  return `/users/${encodeURIComponent(username)}`;
}

/** Cursor-paged path for `GET /users/{username}/followers` or `/following`. */
export function userFollowsPath(
  username: string,
  kind: FollowListKind,
  { cursor = null, limit }: { cursor?: string | null; limit?: number } = {},
): string {
  const params = new URLSearchParams();
  if (limit !== undefined) params.set("limit", String(limit));
  if (cursor) params.set("cursor", cursor);
  const query = params.toString();
  return `${userPath(username)}/${kind}${query ? `?${query}` : ""}`;
}

/** Stage a registration: resolves once the confirmation email is queued and does not sign
 *  in (`/confirm-registration` sets the session cookie). */
export function register(
  body: components["schemas"]["RegisterRequest"],
): Promise<components["schemas"]["RegisterResponse"]> {
  return apiFetch("/auth/register", { method: "POST", body: JSON.stringify(body) });
}

export function updateMyProfile(body: UserProfileUpdate): Promise<User> {
  return apiFetch<User>("/users/me", {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Upload a profile picture. The backend strips metadata and stores one JPEG on our own
 *  media host, so viewers never load an owner-chosen address. `FormData`: `apiFetch` leaves
 *  the boundary header to the browser and still attaches the CSRF token. */
export function uploadMyAvatar(file: File): Promise<User> {
  const body = new FormData();
  body.append("file", file);
  return apiFetch<User>("/users/me/avatar", { method: "PUT", body });
}

export function deleteMyAvatar(): Promise<User> {
  return apiFetch<User>("/users/me/avatar", { method: "DELETE" });
}

export function followUser(username: string): Promise<void> {
  return apiFetch(`${userPath(username)}/follow`, { method: "POST" });
}

export function unfollowUser(username: string): Promise<void> {
  return apiFetch(`${userPath(username)}/follow`, { method: "DELETE" });
}

/** Shape of `GET /users/{username}`. */
export type PublicProfile = components["schemas"]["UserProfile"];

/** Shape of `GET /users/{username}/stats`. Every field describes the analyst's live
 *  `geolocated` and `draft` events: `activity` is one zero-filled bucket per month, oldest
 *  first; `source_hosts` + `other_hosts_count` + `no_source_count` add up to `total_events`. */
export type UserStats = components["schemas"]["UserStatsRead"];

/** Security: `<a href>` is only safe if the destination parses as http(s). Auto-links pasted
 *  URLs, keeps handle-style values (`@me`, `me#1234`) as text, and keeps `javascript:` out
 *  of anchor targets. */
function asHttpUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  return parseHttp(value.trim())?.toString() ?? null;
}

/** Hosts whose URLs name a profile on the platform, canonical first (a parsed handle links
 *  to it); bare hosts only, the parser folds `www.`. */
const SOCIAL_HOSTS: Record<"x" | "bluesky" | "github", readonly string[]> = SOCIAL_PROFILE_HOSTS;

/** Each platform's account-name rule. A value the platform would refuse neither links nor
 *  prints as a handle. */
const SOCIAL_HANDLE_PATTERN: Record<"x" | "bluesky" | "github", RegExp> = {
  x: new RegExp(SOCIAL_HANDLE_PATTERNS.x),
  bluesky: new RegExp(SOCIAL_HANDLE_PATTERNS.bluesky),
  github: new RegExp(SOCIAL_HANDLE_PATTERNS.github),
};

/** The account a stored X, Bluesky, or GitHub value names, or `{ handle: null }`; the href and
 *  the printed text both run off this parse. */
function parseSocialLink(
  platform: "x" | "bluesky" | "github",
  value: string
): { handle: string | null } {
  const trimmed = value.trim();
  const url = asHttpUrl(trimmed);

  if (url) {
    const parsed = new URL(url);
    const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    if (!SOCIAL_HOSTS[platform].includes(host)) return { handle: null };
    if (parsed.search || parsed.hash) return { handle: null };
    const segments = parsed.pathname.split("/").filter(Boolean);
    if (platform === "bluesky") {
      if (segments.length !== 2 || segments[0].toLowerCase() !== "profile") {
        return { handle: null };
      }
      const raw = segments[1].replace(/^@/, "");
      return {
        handle: SOCIAL_HANDLE_PATTERN.bluesky.test(raw) ? raw.toLowerCase() : null,
      };
    }
    if (segments.length !== 1) return { handle: null };
    return {
      handle: SOCIAL_HANDLE_PATTERN[platform].test(segments[0])
        ? segments[0]
        : null,
    };
  }

  const handle = trimmed.replace(/^@/, "");
  if (!SOCIAL_HANDLE_PATTERN[platform].test(handle)) return { handle: null };
  return { handle: platform === "bluesky" ? handle.toLowerCase() : handle };
}

/** Resolve a link value to a clickable href, or `null`. X, Bluesky, and GitHub build the canonical
 *  profile URL from the account the value names (a foreign host resolves to nothing, so a
 *  brand mark never points at someone else's server). Website passes the `asHttpUrl` sniff
 *  (keeps `javascript:` out of the DOM). Discord has no profile URL. */
export function resolveLinkHref(
  platform: keyof ExternalLinks,
  value: string | null | undefined
): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (!trimmed) return null;

  if (platform === "bluesky") {
    const { handle } = parseSocialLink("bluesky", trimmed);
    return handle ? `https://${SOCIAL_HOSTS.bluesky[0]}/profile/${handle}` : null;
  }
  if (platform === "x" || platform === "github") {
    const { handle } = parseSocialLink(platform, trimmed);
    return handle ? `https://${SOCIAL_HOSTS[platform][0]}/${handle}` : null;
  }
  if (platform === "website") return asHttpUrl(trimmed);
  return null;
}

/** The text to print for a link value (the href stays `resolveLinkHref`'s). X, Bluesky, and GitHub
 *  print the handle with `@`; Website drops the scheme and trailing slash; anything else
 *  prints as stored, since only its owner can vouch for it. */
export function displayLinkValue(
  platform: keyof ExternalLinks,
  value: string | null | undefined
): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) return "";

  if (platform === "x" || platform === "bluesky" || platform === "github") {
    const { handle } = parseSocialLink(platform, trimmed);
    return handle ? `@${handle}` : trimmed;
  }

  if (platform === "website") {
    const url = asHttpUrl(trimmed);
    if (url) return url.replace(/^https?:\/\//i, "").replace(/\/$/, "");
  }

  return trimmed;
}
