import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeMap, mapStub, resetMaplibreStub } from "@/test/maplibreStub";

import { GoogleSatelliteAttribution } from "./GoogleSatelliteAttribution";

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

describe("<GoogleSatelliteAttribution>", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    resetMaplibreStub();
    fakeMap.getZoom.mockReturnValue(15);
    fakeMap.getBounds.mockReturnValue({
      getNorth: () => 31.52,
      getSouth: () => 31.5,
      getEast: () => 34.48,
      getWest: () => 34.46,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders Google Maps branding and updates dynamic copyright on viewport moves", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ copyright: "Map data ©2027 Google, Airbus" }), { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ copyright: "Map data ©2027 Google, Maxar" }), { status: 200 }),
      );

    render(<GoogleSatelliteAttribution apiKey="AIzaKey" sessionToken="sess-1" />);
    expect(screen.getByText("Google Maps")).toBeInTheDocument();

    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByText("Map data ©2027 Google, Airbus")).toBeInTheDocument();
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Same bounds skip duplicate viewport requests.
    mapStub.fire("moveend");
    await act(async () => {
      vi.advanceTimersByTime(300);
      await Promise.resolve();
    });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // Moved bounds fetch the updated copyright string.
    fakeMap.getBounds.mockReturnValue({
      getNorth: () => 13.6,
      getSouth: () => 13.59,
      getEast: () => 43.97,
      getWest: () => 43.96,
    });
    mapStub.fire("moveend");
    await act(async () => {
      vi.advanceTimersByTime(300);
      await Promise.resolve();
    });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Map data ©2027 Google, Maxar")).toBeInTheDocument();
  });
});
