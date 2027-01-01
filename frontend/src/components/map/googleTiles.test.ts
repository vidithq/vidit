import { validateStyleMin } from "@maplibre/maplibre-gl-style-spec";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  clearGoogleTilesSessionCache,
  createGoogleSatelliteSession,
  fetchGoogleViewportCopyright,
  getCachedGoogleSatelliteSession,
  GOOGLE_SATELLITE_SOURCE,
  googleSatelliteStyle,
  normalizeViewportBounds,
  viewportBoundsKey,
} from "./googleTiles";

describe("googleTiles", () => {
  afterEach(() => {
    clearGoogleTilesSessionCache();
    vi.restoreAllMocks();
  });

  it("creates a 2D satellite session and reuses it in memory while fresh", async () => {
    const expirySeconds = Math.floor(Date.now() / 1000) + 3600;
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          session: "sess-abc",
          expiry: String(expirySeconds),
          tileWidth: 256,
          tileHeight: 256,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const [first, second] = await Promise.all([
      createGoogleSatelliteSession("AIzaKey"),
      createGoogleSatelliteSession("AIzaKey"),
    ]);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledWith(
      "https://tile.googleapis.com/v1/createSession?key=AIzaKey",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ mapType: "satellite", language: "en-US", region: "US" }),
      }),
    );
    expect(first).toEqual(second);
    expect(first.session).toBe("sess-abc");
    expect(getCachedGoogleSatelliteSession("AIzaKey")?.session).toBe("sess-abc");

    const third = await createGoogleSatelliteSession("AIzaKey");
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(third).toBe(first);
  });

  it("refreshes the session once within the expiry margin", async () => {
    const now = 1_700_000_000_000;
    const soonExpirySeconds = Math.floor((now + 60_000) / 1000);
    const laterExpirySeconds = Math.floor((now + 7_200_000) / 1000);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ session: "sess-old", expiry: String(soonExpirySeconds) }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ session: "sess-new", expiry: String(laterExpirySeconds) }), {
          status: 200,
        }),
      );

    await createGoogleSatelliteSession("AIzaKey", now);
    expect(getCachedGoogleSatelliteSession("AIzaKey", now)).toBeNull();
    const refreshed = await createGoogleSatelliteSession("AIzaKey", now);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(refreshed.session).toBe("sess-new");
  });

  it("clears pending state on failure so a later attempt retries", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("Forbidden", { status: 403 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ session: "sess-ok" }), { status: 200 }),
      );

    await expect(createGoogleSatelliteSession("AIzaKey")).rejects.toThrow("403");
    const recovered = await createGoogleSatelliteSession("AIzaKey");
    expect(recovered.session).toBe("sess-ok");
  });

  it("builds a valid MapLibre raster style with direct Google 2D tile URLs", () => {
    const style = googleSatelliteStyle("AIza+Key", {
      session: "tok/1",
      expiryMs: Date.now() + 3600_000,
      tileWidth: 256,
      tileHeight: 256,
    });
    expect(validateStyleMin(style)).toEqual([]);
    const source = style.sources[GOOGLE_SATELLITE_SOURCE] as {
      type: string;
      tiles: string[];
      tileSize: number;
      maxzoom: number;
    };
    expect(source.type).toBe("raster");
    expect(source.tileSize).toBe(256);
    expect(source.maxzoom).toBe(22);
    expect(source.tiles).toEqual([
      "https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session=tok%2F1&key=AIza%2BKey",
    ]);
  });

  it("normalizes viewport bounds and reads the dynamic copyright string", async () => {
    expect(
      normalizeViewportBounds({ zoom: 16.4, north: 95, south: -95, east: 200, west: -200 }),
    ).toEqual({ zoom: 16, north: 85.0511, south: -85.0511, east: 180, west: -180 });
    expect(
      viewportBoundsKey({ zoom: 14.2, north: 31.51234, south: 31.50111, east: 34.47, west: 34.45 }),
    ).toBe("14:31.512:31.501:34.470:34.450");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ copyright: "Map data ©2027 Google, Airbus" }), { status: 200 }),
    );
    const copyright = await fetchGoogleViewportCopyright("AIzaKey", "sess-1", {
      zoom: 17.2,
      north: 31.52,
      south: 31.5,
      east: 34.48,
      west: 34.46,
    });
    expect(copyright).toBe("Map data ©2027 Google, Airbus");
    const calledUrl = String(fetchSpy.mock.calls[0]?.[0] ?? "");
    expect(calledUrl).toContain("https://tile.googleapis.com/tile/v1/viewport?");
    expect(calledUrl).toContain("session=sess-1");
    expect(calledUrl).toContain("key=AIzaKey");
    expect(calledUrl).toContain("zoom=17");
  });
});
