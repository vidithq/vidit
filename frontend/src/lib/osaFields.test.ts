import { describe, expect, it } from "vitest";

import {
  formatRadius,
  locationOverlayBounds,
  secondaryEventTimes,
  wikidataTopicUrl,
} from "./osaFields";

describe("OSA field helpers", () => {
  it("builds Wikidata topic URLs", () => {
    expect(wikidataTopicUrl("Q42")).toBe("https://www.wikidata.org/wiki/Q42");
  });

  it("formats radius in metres and kilometres", () => {
    expect(formatRadius(250)).toBe("±250 m");
    expect(formatRadius(1250)).toBe("±1.3 km");
  });

  it("skips a single bare occurred mirror in secondaryEventTimes and keeps extra statements", () => {
    expect(
      secondaryEventTimes({
        occurred_date: "2026-06-01",
        occurred_time: null,
        times: [
          { id: "t1", role: "occurred", value: "2026-06-01", confidence: null, source_id: null },
        ],
      }),
    ).toEqual([]);

    const extra = secondaryEventTimes({
      occurred_date: "2026-06-01",
      occurred_time: null,
      times: [
        { id: "t1", role: "occurred", value: "2026-06-01", confidence: null, source_id: null },
        { id: "t2", role: "observed", value: "2026-06-01T12:00:00Z", confidence: "probable", source_id: "s1" },
      ],
    });
    expect(extra).toHaveLength(1);
    expect(extra[0].id).toBe("t2");

    // An occurred statement carrying confidence or uncertainty is not suppressed.
    const uncertain = secondaryEventTimes({
      occurred_date: "2026-06-01",
      occurred_time: null,
      times: [
        { id: "t1", role: "occurred", value: "2026-06-01/2026-06-03", confidence: "possible", source_id: null },
      ],
    });
    expect(uncertain).toHaveLength(1);
  });

  it("computes overlay bounds for footprint polygons and proof points", () => {
    expect(locationOverlayBounds({ lat: 48, lng: 37 }, null, [])).toBeNull();
    const bounds = locationOverlayBounds(
      { lat: 48.0, lng: 37.0 },
      {
        type: "Polygon",
        coordinates: [
          [
            [37.0, 48.0],
            [37.2, 48.0],
            [37.2, 48.2],
            [37.0, 48.2],
            [37.0, 48.0],
          ],
        ],
      },
      [{ lat: 48.3, lng: 37.3 }],
    );
    expect(bounds).toEqual({ south: 48.0, north: 48.3, west: 37.0, east: 37.3 });
  });
});
