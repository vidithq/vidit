import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getRuntimeConfig,
  readServerRuntimeConfig,
  serializeRuntimeConfig,
} from "./runtimeConfig";

describe("runtimeConfig", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    delete window.__VIDIT_CONFIG__;
  });

  it("reads live process.env values on the server", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", " https://api.example.test/api/v1 ");
    vi.stubEnv("NEXT_PUBLIC_MEDIA_HOST", "media.example.test");
    vi.stubEnv("NEXT_PUBLIC_LEGACY_MEDIA_HOST", "old.example.test");
    vi.stubEnv("NEXT_PUBLIC_DEMO_VIDEO_URL", "https://media.example.test/demo.mp4");
    vi.stubEnv("NEXT_PUBLIC_LEGAL_HOSTS", '[{"name":"Host","role":"R","address":"A"}]');
    vi.stubEnv("NEXT_PUBLIC_GOOGLE_MAP_TILES_API_KEY", "  AIza-test-key  ");

    expect(readServerRuntimeConfig()).toEqual({
      apiUrl: "https://api.example.test/api/v1",
      mediaHost: "media.example.test",
      legacyMediaHost: "old.example.test",
      demoVideoUrl: "https://media.example.test/demo.mp4",
      legalHosts: '[{"name":"Host","role":"R","address":"A"}]',
      googleMapTilesApiKey: "AIza-test-key",
    });
  });

  it("prefers window.__VIDIT_CONFIG__ in the browser and falls back to env", () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://env.example.test/api/v1");
    vi.stubEnv("NEXT_PUBLIC_MEDIA_HOST", "env-media.example.test");
    window.__VIDIT_CONFIG__ = {
      apiUrl: "https://runtime.example.test/api/v1",
      mediaHost: "",
    };

    const config = getRuntimeConfig();
    expect(config.apiUrl).toBe("https://runtime.example.test/api/v1");
    expect(config.mediaHost).toBe("env-media.example.test");
  });

  it("escapes HTML-significant characters when serializing for an inline script", () => {
    const serialized = serializeRuntimeConfig({
      apiUrl: "https://api.example.test/api/v1",
      mediaHost: "media.example.test",
      legacyMediaHost: "",
      demoVideoUrl: "",
      legalHosts: '</script><script>alert("x")</script>&\u2028\u2029',
      googleMapTilesApiKey: "",
    });

    expect(serialized).not.toContain("<");
    expect(serialized).not.toContain(">");
    expect(serialized).not.toContain("&");
    expect(serialized).not.toContain("\u2028");
    expect(serialized).not.toContain("\u2029");
    expect(JSON.parse(serialized)).toMatchObject({
      apiUrl: "https://api.example.test/api/v1",
      legalHosts: '</script><script>alert("x")</script>&\u2028\u2029',
    });
  });
});
