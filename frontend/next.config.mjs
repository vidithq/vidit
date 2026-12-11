import { execSync } from "node:child_process";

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

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  env: {
    NEXT_PUBLIC_BUILD_VERSION: buildVersion,
  },
  // The share cards read the Montserrat .ttf files at module load through `process.cwd()`. This entry
  // keeps the fonts in their function bundles, without which every dynamic card 500s with ENOENT.
  outputFileTracingIncludes: {
    "**/{opengraph,twitter}-image*": [
      "./src/app/Montserrat-700.ttf",
      "./src/app/Montserrat-500.ttf",
    ],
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
  // Serve backend-generated image derivatives (`_thumb.jpg`, `_hero.jpg`)
  // directly from the configured media host or CDN. Disabling the Next.js
  // image proxy removes build-time host baking and avoids an SSRF proxy
  // surface in the frontend container.
  images: {
    unoptimized: true,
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

export default nextConfig;
