import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CoordinatePair } from "@/lib/coordinates";
import type { EventProofPoint, LocationFootprint } from "@/lib/osaFields";

// MapLibre cannot load under jsdom: the stub records what the form hands its map.
interface MapStubProps {
  point: CoordinatePair | null;
  footprint?: LocationFootprint | null;
  proofPoints?: readonly EventProofPoint[];
  onPick?: (pair: CoordinatePair) => void;
  goTo?: CoordinatePair | null;
}
const mapProps = vi.fn<(props: MapStubProps) => void>();
vi.mock("next/dynamic", () => ({
  default: () =>
    function MapStub(props: MapStubProps) {
      mapProps(props);
      return <div data-testid="map" />;
    },
}));

import { LocationPicker } from "./LocationPicker";

const baseProps = {
  lat: "",
  setLat: () => {},
  lng: "",
  setLng: () => {},
};

const lastMap = () => mapProps.mock.lastCall![0];

beforeEach(() => mapProps.mockClear());

describe("LocationPicker", () => {
  it("renders the subject pair under Coordinates, with its ? help", () => {
    render(<LocationPicker {...baseProps} />);
    expect(screen.getByText("Coordinates")).toBeInTheDocument();
    expect(screen.getAllByLabelText("Latitude")).toHaveLength(1);
    expect(screen.getAllByLabelText("Longitude")).toHaveLength(1);
  });

  it("leaves the capture position to the sources", () => {
    render(<LocationPicker {...baseProps} />);
    expect(screen.queryByText("Capture position")).toBeNull();
  });

  it("flags the Latitude and Longitude fields red when the coordinates are missing", () => {
    render(<LocationPicker {...baseProps} invalid />);
    expect(screen.getByLabelText("Latitude")).toBeInvalid();
    expect(screen.getByLabelText("Longitude")).toBeInvalid();
  });

  it("shows the map with no pin while the pair is empty or refused", () => {
    const { rerender } = render(<LocationPicker {...baseProps} />);
    expect(screen.getByTestId("map")).toBeInTheDocument();
    expect(lastMap().point).toBeNull();
    rerender(<LocationPicker {...baseProps} lat="91" lng="37.8" />);
    expect(lastMap().point).toBeNull();
  });

  it("writes the coordinates a click or a drag on the map picks, at 6 decimals", () => {
    const setLat = vi.fn();
    const setLng = vi.fn();
    render(<LocationPicker {...baseProps} setLat={setLat} setLng={setLng} />);
    act(() => lastMap().onPick!({ lat: 48.0125999871, lng: 37.80240001 }));
    expect(setLat).toHaveBeenLastCalledWith("48.012600");
    expect(setLng).toHaveBeenLastCalledWith("37.802400");
  });

  it("moves the pin and the camera to a typed pair, and only the pin to a picked one", () => {
    const { rerender } = render(<LocationPicker {...baseProps} lat="48.5" lng="37.8" />);
    // The pair the form opened with is the map's own frame.
    expect(lastMap()).toMatchObject({ point: { lat: 48.5, lng: 37.8 }, goTo: null });

    rerender(<LocationPicker {...baseProps} lat="48.6" lng="37.9" />);
    expect(lastMap()).toMatchObject({
      point: { lat: 48.6, lng: 37.9 },
      goTo: { lat: 48.6, lng: 37.9 },
    });

    act(() => lastMap().onPick!({ lat: 48.7, lng: 38 }));
    rerender(<LocationPicker {...baseProps} lat="48.700000" lng="38.000000" />);
    expect(lastMap()).toMatchObject({
      point: { lat: 48.7, lng: 38 },
      goTo: { lat: 48.6, lng: 37.9 },
    });
  });

  it("edits optional confidence and radius and passes footprint and proof points to the map", () => {
    const setConfidence = vi.fn();
    const setRadiusM = vi.fn();
    const footprint: LocationFootprint = {
      type: "Polygon",
      coordinates: [[[37.8, 48.0], [37.9, 48.0], [37.9, 48.1], [37.8, 48.0]]],
    };
    const proofPoints: EventProofPoint[] = [
      { id: "pp1", role: "landmark", label: "Bridge", lat: 48.05, lng: 37.85, confidence: null, source_id: null },
    ];
    render(
      <LocationPicker
        {...baseProps}
        confidence="probable"
        setConfidence={setConfidence}
        radiusM="250"
        setRadiusM={setRadiusM}
        footprint={footprint}
        proofPoints={proofPoints}
      />,
    );
    fireEvent.change(screen.getByLabelText("Location confidence"), {
      target: { value: "certain" },
    });
    expect(setConfidence).toHaveBeenCalledWith("certain");
    fireEvent.change(screen.getByLabelText("Radius (m)"), {
      target: { value: "500" },
    });
    expect(setRadiusM).toHaveBeenCalledWith("500");
    expect(lastMap().footprint).toEqual(footprint);
    expect(lastMap().proofPoints).toEqual(proofPoints);
  });
});
