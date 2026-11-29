import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TimelineScrubber } from "./TimelineScrubber";

const DAYS = [
  { date: "2024-01-01", count: 2 },
  { date: "2024-03-01", count: 1 },
];

describe("<TimelineScrubber>", () => {
  it("pauses playback when typing into start or end date inputs", () => {
    const setStart = vi.fn();
    const setEnd = vi.fn();
    const setPlaying = vi.fn();

    render(
      <TimelineScrubber
        days={DAYS}
        label="Event date"
        start="2024-01-01"
        setStart={setStart}
        end="2024-02-15"
        setEnd={setEnd}
        playing
        setPlaying={setPlaying}
      />,
    );

    fireEvent.change(screen.getByLabelText("Event date window start date"), {
      target: { value: "2024-01-10" },
    });
    expect(setPlaying).toHaveBeenCalledWith(false);
    expect(setStart).toHaveBeenCalledWith("2024-01-10");

    setPlaying.mockClear();
    fireEvent.change(screen.getByLabelText("Event date window end date"), {
      target: { value: "2024-02-20" },
    });
    expect(setPlaying).toHaveBeenCalledWith(false);
    expect(setEnd).toHaveBeenCalledWith("2024-02-20");
  });
});
