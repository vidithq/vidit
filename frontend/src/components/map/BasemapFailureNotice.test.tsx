import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mapStub } from "@/test/maplibreStub";
import { BasemapFailureNotice } from "./BasemapFailureNotice";

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

const NOTICE = /basemap provider does not respond/;

function tileFails(sourceId: string) {
  mapStub.fire("error", { sourceId, tile: {}, error: new Error("Failed to fetch") });
}

function tileLoads(sourceId: string) {
  mapStub.fire("sourcedata", { sourceId, tile: {}, dataType: "source" });
}

beforeEach(() => {
  mapStub.sourceTypes.set("s2cloudless-2016", "raster");
  render(<BasemapFailureNotice />);
});

describe("<BasemapFailureNotice>", () => {
  it("says the provider does not respond once the map rests with none of its tiles loaded", () => {
    tileFails("s2cloudless-2016");
    expect(screen.queryByText(NOTICE)).toBeNull();
    mapStub.fire("idle");
    expect(screen.getByRole("status")).toHaveTextContent(NOTICE);
  });

  it("stays quiet while some tiles of the basemap still load", () => {
    tileFails("s2cloudless-2016");
    tileLoads("s2cloudless-2016");
    mapStub.fire("idle");
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("leaves once a tile of the basemap loads again", () => {
    tileFails("s2cloudless-2016");
    mapStub.fire("idle");
    tileLoads("s2cloudless-2016");
    mapStub.fire("idle");
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("leaves when another basemap replaces the failing one", () => {
    tileFails("s2cloudless-2016");
    mapStub.fire("idle");
    mapStub.sourceTypes.delete("s2cloudless-2016");
    mapStub.fire("styledata");
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("ignores an overlay that fails to load", () => {
    mapStub.sourceTypes.set("fire-detections", "geojson");
    mapStub.sourceTypes.set("gibs-true-colour", "raster");
    tileFails("fire-detections");
    tileFails("gibs-true-colour");
    mapStub.fire("idle");
    expect(screen.queryByText(NOTICE)).toBeNull();
  });

  it("shows the notice immediately when the caller reports a setup failure", () => {
    render(<BasemapFailureNotice failed />);
    expect(screen.getAllByRole("status").some((el) => NOTICE.test(el.textContent ?? ""))).toBe(true);
  });
});
