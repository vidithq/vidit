import { act, render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { mapStub } from "@/test/maplibreStub";
import { SatelliteOverlays } from "./SatelliteOverlays";

vi.mock("react-map-gl/maplibre", () => import("@/test/maplibreStub"));

let settle: { resolve: () => void; reject: () => void };
vi.mock("./gibs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./gibs")>()),
  loadFireDetections: () =>
    new Promise((resolve, reject) => {
      settle = {
        resolve: () => resolve({ type: "FeatureCollection", features: [] }),
        reject: () => reject(new Error("GIBS fire detections: 503")),
      };
    }),
}));

function mount(props: { imagery: boolean; fires: boolean }) {
  const onLoadingChange = vi.fn();
  const view = render(<SatelliteOverlays {...props} brightness="dark" onLoadingChange={onLoadingChange} />);
  return { onLoadingChange, view };
}

describe("<SatelliteOverlays> loading", () => {
  it("loads while the imagery tiles in view load, and stops once they are in", () => {
    const { onLoadingChange } = mount({ imagery: true, fires: false });
    mapStub.sourceLoaded.set("gibs-true-colour", false);
    mapStub.fire("dataloading");
    expect(onLoadingChange).toHaveBeenLastCalledWith(true);
    mapStub.sourceLoaded.set("gibs-true-colour", true);
    mapStub.fire("idle");
    expect(onLoadingChange).toHaveBeenLastCalledWith(false);
  });

  it("loads again when a move asks for new imagery tiles", () => {
    const { onLoadingChange } = mount({ imagery: true, fires: false });
    mapStub.sourceLoaded.set("gibs-true-colour", false);
    mapStub.fire("moveend");
    expect(onLoadingChange).toHaveBeenLastCalledWith(true);
  });

  it("loads until the fire detections arrive and their source has them", async () => {
    const { onLoadingChange } = mount({ imagery: false, fires: true });
    expect(onLoadingChange).toHaveBeenLastCalledWith(true);
    mapStub.sourceLoaded.set("fire-detections", false);
    await act(async () => settle.resolve());
    mapStub.fire("data");
    expect(onLoadingChange).toHaveBeenLastCalledWith(true);
    mapStub.sourceLoaded.set("fire-detections", true);
    mapStub.fire("idle");
    expect(onLoadingChange).toHaveBeenLastCalledWith(false);
  });

  it("stops loading when the fire detections fail", async () => {
    const { onLoadingChange } = mount({ imagery: false, fires: true });
    expect(onLoadingChange).toHaveBeenLastCalledWith(true);
    await act(async () => settle.reject());
    expect(onLoadingChange).toHaveBeenLastCalledWith(false);
  });

  it("reports no loading once the overlays unmount", () => {
    const { onLoadingChange, view } = mount({ imagery: true, fires: false });
    mapStub.sourceLoaded.set("gibs-true-colour", false);
    mapStub.fire("dataloading");
    view.unmount();
    expect(onLoadingChange).toHaveBeenLastCalledWith(false);
  });
});
