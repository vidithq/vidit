import { execSync } from "node:child_process";

import { withSentryConfig } from "@sentry/nextjs/config";

import { copyMaplibreWorker } from "./scripts/copy-maplibre-worker.mjs";

/**
 * Build-time version string baked into NEXT_PUBLIC_BUILD_VERSION so the
 * "Beta · v..." badge can show the actually deployed ref.
 *
 * Resolution order:
 *  1. NEXT_PUBLIC_BUILD_VERSION already set in the build environment (set it
 *     explicitly so the value is auditable in the build logs).
 *  2. `git describe --tags --always --dirty` — picks up the closest tag and
 *     the commits-past-tag suffix when not exactly on a tag. Requires
 *     the full git history (fetch-depth: 0 on a CI checkout).
 *  3. "dev" — final fallback so an env without git history still builds.
 *     The badge renders this verbatim (no "v" prefix).
 */
function resolveBuildVersion() {
  if (process.env.NEXT_PUBLIC_BUILD_VERSION) {
    return process.env.NEXT_PUBLIC_BUILD_VERSION;
  }
  try {
    return execSync("git describe --tags --always --dirty", {
      stdio: ["ignore", "pipe", "ignore"],
    })
      .toString()
      .trim();
  } catch {
    return "dev";
  }
}

const buildVersion = resolveBuildVersion();

// Runs on every `next dev`, `next build` and `next start`, whatever script
// invoked it, so the map worker under `public/` always matches the installed
// maplibre-gl.
copyMaplibreWorker();

/**
 * True when the backend this build talks to is local, i.e. when the
 * `localhost:8000` remotePattern below is the live media host. Next loads the
 * `.env*` files before evaluating this config, so NEXT_PUBLIC_API_URL is
 * already set here.
 */
function apiIsLocal() {
  try {
    const host = new URL(process.env.NEXT_PUBLIC_API_URL ?? "").hostname;
    return host === "localhost" || host === "127.0.0.1";
  } catch {
    return false;
  }
}

/**
 * Hostname a deployment serves media from, read the same way as
 * NEXT_PUBLIC_API_URL above (Next loads the `.env*` files before evaluating
 * this config). Bare hostname, no scheme or path: it feeds the
 * `remotePatterns` entry below. Unset, `next/image` allows only the local dev
 * media host (`localhost:8000`). A deployment sets it in the build
 * environment: to its CDN host, or to its bucket endpoint when it serves media
 * from S3 without a CDN.
 */
const mediaHost = process.env.NEXT_PUBLIC_MEDIA_HOST;

/** @type {import('next').NextConfig} */
const nextConfig = {
  env: {
    NEXT_PUBLIC_BUILD_VERSION: buildVersion,
  },
  // The share cards read the Montserrat .ttf at module load through `process.cwd()`. This entry
  // keeps the font in their function bundles, without which every dynamic card 500s with ENOENT.
  outputFileTracingIncludes: {
    "**/{opengraph,twitter}-image*": ["./src/app/Montserrat-700.ttf"],
  },
  // `/icon/android-192` is the email header image (backend `email_layout._LOGO_PATH`), in
  // emails already sent too; change both.
  async rewrites() {
    return [
      { source: "/icon/:size(android-192|android-512)", destination: "/icon/:size.png" },
    ];
  },
  // Legacy /collections URLs moved to /cases; /detections moved to /drafts.
  async redirects() {
    return [
      { source: "/collections", destination: "/cases", statusCode: 301 },
      { source: "/collections/:path*", destination: "/cases/:path*", statusCode: 301 },
      {
        source: "/profile/:username/detections",
        destination: "/profile/:username/drafts",
        statusCode: 301,
      },
      {
        source: "/profile/:username/detections/review",
        destination: "/profile/:username/drafts",
        statusCode: 301,
      },
    ];
  },
  // Tightly-scoped allowlist for `next/image`. Only the hosts we actually
  // serve media from belong here — third-party hosts (picsum, unpkg, user
  // avatar URLs from arbitrary domains, etc.) must stay outside the
  // optimizer and render as plain `<img>` instead.
  //
  // Deployed media lives behind the CDN `mediaHost` names (see above), when
  // set. Local dev media is served by the FastAPI
  // backend's `/local-storage/...` route (see
  // `backend/app/services/storage.py::LocalStorage`).
  images: {
    remotePatterns: [
      ...(mediaHost ? [{ protocol: "https", hostname: mediaHost }] : []),
      { protocol: "http", hostname: "localhost", port: "8000" },
    ],
    // Next 16's optimizer resolves each upstream host and refuses to fetch when
    // it lands on a private / loopback IP (an SSRF guard), which returns 400 for
    // the `localhost:8000` dev-media host above even though it matches a
    // remotePattern. Re-allow local IPs exactly when the backend is local
    // (keyed off the API host, not NODE_ENV, so a local `next start` still gets
    // its images); against a deployed backend media is the public CDN host
    // and the guard stays on where it matters.
    dangerouslyAllowLocalIP: apiIsLocal(),
  },
  // Security response headers, applied to every route (the authenticated
  // /submit, /settings, /admin pages included). Defense-in-depth: these don't
  // replace input validation, they limit what a bug (or a compromised
  // dependency) can do to the browser.
  //
  // A full resource CSP (script-src / style-src / img-src, etc.) is a
  // deliberate follow-up, not included here: Next's inline bootstrap scripts,
  // the maplibre worker/blob usage in the map view, and the BlockNote rich-text editor
  // all need directives worked out carefully, and getting them wrong breaks
  // the app rather than just narrowing it. This only locks down framing.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          {
            // Blocks the app from being rendered inside a frame/iframe on
            // another origin, closing off clickjacking (an attacker
            // overlaying invisible controls on top of the real UI).
            key: "X-Frame-Options",
            value: "DENY",
          },
          {
            // Stops the browser from guessing content types and executing,
            // say, an uploaded image as if it were HTML/JS (MIME-sniffing).
            key: "X-Content-Type-Options",
            value: "nosniff",
          },
          {
            // Sends the full referrer only to same-origin requests, and only
            // the origin (no path/query) cross-origin, so URLs carrying
            // sensitive path segments or tokens don't leak to third parties.
            key: "Referrer-Policy",
            value: "strict-origin-when-cross-origin",
          },
          {
            // frame-ancestors is the CSP-level equivalent of X-Frame-Options
            // and is respected by browsers that ignore the older header;
            // kept scoped to framing only, see the comment above.
            key: "Content-Security-Policy",
            value: "frame-ancestors 'none'",
          },
        ],
      },
    ];
  },
};

// `withSentryConfig` wraps `next build` to upload source maps to Sentry and
// auto-instruments the framework hooks. The plugin gracefully no-ops when
// `SENTRY_AUTH_TOKEN` / `SENTRY_ORG` / `SENTRY_PROJECT` are unset — useful
// during local dev and the bootstrap phase before the Sentry project is
// created. `silent: !process.env.CI` keeps local builds quiet; CI prints the
// upload diagnostics so a misconfigured deploy is obvious in the run summary.
export default withSentryConfig(nextConfig, {
  org: process.env.SENTRY_ORG,
  project: process.env.SENTRY_PROJECT,
  authToken: process.env.SENTRY_AUTH_TOKEN,
  silent: !process.env.CI,
  // Proxy browser envelopes through a same-origin `/monitoring` route.
  // uBlock, Brave shields, AdGuard, and most tracking-protection lists block
  // direct POSTs to `*.ingest.sentry.io` with ERR_BLOCKED_BY_CLIENT, and an
  // OSINT audience runs those blockers near-universally; without the tunnel
  // most client errors would never arrive.
  tunnelRoute: "/monitoring",
  // Don't expose source maps on the public CDN — Sentry needs them to
  // symbolicate, but anyone with curl shouldn't get them for free.
  hideSourceMaps: true,
});
