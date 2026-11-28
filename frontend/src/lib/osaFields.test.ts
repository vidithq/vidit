import { describe, expect, it } from "vitest";

import {
  buildEventTimesPayload,
  buildProofPointsPayload,
  formatRadius,
  isOsaTopic,
  locationOverlayBounds,
  normalizeOsaTopic,
  parsePositiveRadius,
  secondaryEventTimes,
  wikidataTopicUrl,
} from "./osaFields";

describe("OSA field helpers", () => {
  it("validates and normalizes Wikidata QIDs and builds their URLs", () => {
    expect(isOsaTopic("Q110999040")).toBe(true);
    expect(isOsaTopic("Q1")).toBe(true);
    expect(isOsaTopic("Q0")).toBe(false);
    expect(isOsaTopic("12345")).toBe(false);
    expect(normalizeOsaTopic(" q42 ")).toBe("Q42");
    expect(wikidataTopicUrl("Q42")).toBe("https://www.wikidata.org/wiki/Q42");
  });

  it("formats radius in metres and kilometres and rejects non-positive inputs", () => {
    expect(formatRadius(250)).toBe("±250 m");
    expect(formatRadius(1250)).toBe("±1.3 km");
    expect(parsePositiveRadius("250")).toBe(250);
    expect(parsePositiveRadius("0")).toBeNull();
    expect(parsePositiveRadius("-5")).toBeNull();
    expect(parsePositiveRadius("")).toBeNull();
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

  it("builds times and proof_points payloads with source indices for observed and camera entries", () => {
    const times = buildEventTimesPayload(
      "2026-06-01",
      "10:30",
      [
        { key: "k1", role: "observed", value: "2026-06-01T11:00:00Z", confidence: "certain", sourceIndex: null },
        { key: "k2", role: "valid", value: "   ", confidence: null, sourceIndex: null },
      ],
      2,
    );
    expect(times).toEqual([
      { role: "occurred", value: "2026-06-01T10:30:00Z" },
      { role: "observed", value: "2026-06-01T11:00:00Z", confidence: "certain", source_index: 0 },
    ]);

    const points = buildProofPointsPayload(
      [
        { key: "p1", role: "landmark", label: "Water tower", lat: "48.01", lng: "37.81", confidence: "certain", sourceIndex: null },
        { key: "p2", role: "camera", label: "", lat: "48.02", lng: "37.82", confidence: null, sourceIndex: null },
        { key: "p3", role: "candidate", label: "Bad", lat: "999", lng: "0", confidence: null, sourceIndex: null },
      ],
      1,
    );
    expect(points).toEqual([
      { role: "landmark", lat: 48.01, lng: 37.81, label: "Water tower", confidence: "certain" },
      { role: "camera", lat: 48.02, lng: 37.82, source_index: 0 },
    ]);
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
