import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { PickableEvent } from "@/lib/cases";
import type { MapBounds } from "@/lib/viewport";
import type { MapPoint } from "@/types";

// MapLibre needs WebGL, so the map is stubbed: it reports what the section
// handed it and offers one pin to click.
vi.mock("@/components/map/Map", () => ({
  default: function MapStub({
    points,
    selectedId,
    fitBounds,
    onPointClick,
    embedded,
  }: {
    points: MapPoint[];
    selectedId?: string | null;
    fitBounds?: MapBounds;
    onPointClick?: (id: string) => void;
    embedded?: boolean;
  }) {
    return (
      <div
        data-testid="map"
        data-points={points.length}
        data-selected={selectedId ?? ""}
        data-bounds={fitBounds ? `${fitBounds.south},${fitBounds.west},${fitBounds.north},${fitBounds.east}` : ""}
        data-embedded={embedded ? "true" : "false"}
      >
        <button type="button" onClick={() => onPointClick?.("e2")}>
          pin e2
        </button>
      </div>
    );
  },
}));

import { CaseCoverage } from "./CaseCoverage";

const item = (id: string, lat: number | null): PickableEvent => ({
  id,
  title: `Strike ${id}`,
  status: "geolocated",
  occurred_date: "2026-03-14",
  coords: lat === null ? null : { lat, lng: 37.6 },
  is_graphic: false,
  media: null,
  tags: [],
});

// Four items; the third has no coordinates so the map skips it.
const ITEMS = [item("e1", 49.1), item("e2", 49.2), item("e3", null), item("e4", 49.4)];

describe("CaseCoverage", () => {
  it("frames all mappable events on the embedded map with fitBounds", async () => {
    render(<CaseCoverage events={ITEMS} />);
    const map = await screen.findByTestId("map");

    expect(screen.getByRole("heading", { name: "Coverage" })).toBeInTheDocument();
    expect(map).toHaveAttribute("data-points", "3");
    expect(map).toHaveAttribute("data-selected", "");
    expect(map).toHaveAttribute("data-bounds", "49.1,37.6,49.4,37.6");
    expect(map).toHaveAttribute("data-embedded", "true");
  });

  it("forwards activeId as selectedId and calls onPointClick when a pin is clicked", async () => {
    const onPointClick = vi.fn();
    const { rerender } = render(
      <CaseCoverage events={ITEMS} activeId="e2" onPointClick={onPointClick} />,
    );
    const map = await screen.findByTestId("map");

    expect(map).toHaveAttribute("data-selected", "e2");

    fireEvent.click(screen.getByRole("button", { name: "pin e2" }));
    expect(onPointClick).toHaveBeenCalledWith("e2");

    rerender(<CaseCoverage events={ITEMS} activeId={null} onPointClick={onPointClick} />);
    expect(map).toHaveAttribute("data-selected", "");
  });

  it("renders no stepper controls, event link row, coordinates row, or keyboard stepping", async () => {
    const onPointClick = vi.fn();
    render(<CaseCoverage events={ITEMS} activeId="e1" onPointClick={onPointClick} />);
    await screen.findByTestId("map");

    expect(screen.queryByRole("button", { name: "Previous" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText("Coordinates")).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(onPointClick).not.toHaveBeenCalled();
  });

  it("hides when no event has coordinates and no emptyMessage is given", () => {
    const { container } = render(<CaseCoverage events={[item("e3", null)]} />);

    expect(container).toBeEmptyDOMElement();
  });

  it("shows emptyMessage when no event has coordinates, then maps once coordinates arrive", async () => {
    const { rerender } = render(
      <CaseCoverage
        events={[item("e3", null)]}
        emptyMessage="The map shows the events you add."
      />,
    );

    expect(screen.getByRole("heading", { name: "Coverage" })).toBeInTheDocument();
    expect(screen.getByText("The map shows the events you add.")).toBeInTheDocument();
    expect(screen.queryByTestId("map")).not.toBeInTheDocument();

    rerender(
      <CaseCoverage
        events={ITEMS}
        emptyMessage="The map shows the events you add."
      />,
    );
    expect(await screen.findByTestId("map")).toHaveAttribute("data-points", "3");
    expect(screen.queryByText("The map shows the events you add.")).not.toBeInTheDocument();
  });
});
