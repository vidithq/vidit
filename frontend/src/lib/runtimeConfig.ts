/** Public runtime configuration read from the server environment and injected
 *  into `window.__VIDIT_CONFIG__` by `RootLayout`, so one container image can
 *  serve any deployment without baking instance hostnames at build time. */
export interface PublicRuntimeConfig {
  apiUrl: string;
  mediaHost: string;
  legacyMediaHost: string;
  demoVideoUrl: string;
  legalHosts: string;
  googleMapTilesApiKey: string;
}

declare global {
  interface Window {
    __VIDIT_CONFIG__?: Partial<PublicRuntimeConfig>;
  }
}

function readEnv(name: string): string {
  if (typeof process === "undefined" || !process.env) {
    return "";
  }
  // Dynamic bracket access keeps Next.js from inlining build-time `undefined`
  // into server bundles when an image is built without instance variables.
  const env = process.env as Record<string, string | undefined>;
  return env[name]?.trim() ?? "";
}

/** Read public configuration from the live Node.js process environment. */
export function readServerRuntimeConfig(): PublicRuntimeConfig {
  return {
    apiUrl: readEnv("NEXT_PUBLIC_API_URL"),
    mediaHost: readEnv("NEXT_PUBLIC_MEDIA_HOST"),
    legacyMediaHost: readEnv("NEXT_PUBLIC_LEGACY_MEDIA_HOST"),
    demoVideoUrl: readEnv("NEXT_PUBLIC_DEMO_VIDEO_URL"),
    legalHosts: readEnv("NEXT_PUBLIC_LEGAL_HOSTS"),
    googleMapTilesApiKey: readEnv("NEXT_PUBLIC_GOOGLE_MAP_TILES_API_KEY"),
  };
}

/** Serialize runtime configuration safely for an inline `<script>` tag. */
export function serializeRuntimeConfig(config: PublicRuntimeConfig): string {
  return JSON.stringify(config)
    .replaceAll("<", "\\u003c")
    .replaceAll(">", "\\u003e")
    .replaceAll("&", "\\u0026")
    .replaceAll("\u2028", "\\u2028")
    .replaceAll("\u2029", "\\u2029");
}

/** Read public configuration on either the server or the browser.
 *  In the browser, `window.__VIDIT_CONFIG__` (injected by `RootLayout`) wins,
 *  falling back to `process.env` so unit tests using `vi.stubEnv` keep working. */
export function getRuntimeConfig(): PublicRuntimeConfig {
  const fromEnv = readServerRuntimeConfig();
  if (typeof window === "undefined") {
    return fromEnv;
  }
  const injected = window.__VIDIT_CONFIG__;
  if (!injected) {
    return fromEnv;
  }
  return {
    apiUrl: injected.apiUrl?.trim() || fromEnv.apiUrl,
    mediaHost: injected.mediaHost?.trim() || fromEnv.mediaHost,
    legacyMediaHost: injected.legacyMediaHost?.trim() || fromEnv.legacyMediaHost,
    demoVideoUrl: injected.demoVideoUrl?.trim() || fromEnv.demoVideoUrl,
    legalHosts: injected.legalHosts?.trim() || fromEnv.legalHosts,
    googleMapTilesApiKey: injected.googleMapTilesApiKey?.trim() || fromEnv.googleMapTilesApiKey,
  };
}
