import { describe, expect, it, vi, beforeEach, type Mock } from "vitest";

import {
  createEvent,
  createEventRequest,
  parseGuessCoords,
  saveVersion,
  updateEventRequest,
  type EventWriteInput,
} from "./events";
import type { SourceCreate } from "./sources";
import { apiFetch } from "./api";

vi.mock("./api", () => ({ apiFetch: vi.fn() }));

const mockFetch = apiFetch as unknown as Mock;

beforeEach(() => {
  mockFetch.mockResolvedValue({ id: "e1" });
});

/** The path, method and parsed JSON body the last apiFetch call carried. */
function lastCall(): [string, string | undefined, Record<string, unknown>] {
  const [path, options] = mockFetch.mock.calls.at(-1) as [string, RequestInit];
  return [path, options.method, JSON.parse(String(options.body)) as Record<string, unknown>];
}
const lastBody = () => lastCall()[2];

const SOURCE: SourceCreate = {
  id: null,
  title: "",
  role: "direct",
  capture_device: "drone",
  captured_at: null,
  capture_position: { lat: 50.1, lng: 30.2 },
  is_graphic: false,
  links: [
    {
      url: "https://t.me/c/1",
      posted_at: "2026-01-02T10:00",
      posted_at_precision: "instant",
      snapshot_url: null,
    },
  ],
  tag_ids: [],
  upload_id: "u1",
  media_id: null,
};

const input: EventWriteInput = {
  title: "Strike on depot",
  lat: 48.5,
  lng: 37.8,
  sources: [SOURCE],
  occurred_date: "2026-01-02",
  proof: '<p>See</p><img src="https://cdn.test/proof/u1/a.jpg">',
  tag_ids: ["t1"],
  conflict_ids: ["c1"],
};

describe("parseGuessCoords", () => {
  it("returns both halves when both are numeric", () => {
    expect(parseGuessCoords("50.1", "30.2")).toEqual({ lat: 50.1, lng: 30.2 });
  });

  it("drops a lone or half-typed pair, and a partially-numeric value", () => {
    expect(parseGuessCoords("50.1", "")).toEqual({});
    expect(parseGuessCoords("abc", "30.2")).toEqual({});
    expect(parseGuessCoords("50.1abc", "30.2")).toEqual({});
  });
});

describe("the event write body", () => {
  it("posts the whole source list and metadata as JSON", async () => {
    await createEvent(input);
    expect(lastBody()).toEqual({
      title: "Strike on depot",
      lat: 48.5,
      lng: 37.8,
      sources: [SOURCE],
      occurred_date: "2026-01-02",
      proof: '<p>See</p><img src="https://cdn.test/proof/u1/a.jpg">',
      tag_ids: ["t1"],
      conflict_ids: ["c1"],
    });
  });

  it("posts an empty source list rather than omitting it", async () => {
    await createEventRequest({ ...input, sources: [] });
    expect(lastBody().sources).toEqual([]);
  });

  it("omits proof when null or undefined and sends it when a string", async () => {
    await createEventRequest({ ...input, proof: null });
    expect("proof" in lastBody()).toBe(false);
    await createEventRequest({ ...input, proof: "" });
    expect(lastBody().proof).toBe("");
  });

  it("posts tag_ids and conflict_ids arrays even when empty", async () => {
    await createEvent({ ...input, tag_ids: [], conflict_ids: [] });
    expect(lastBody().tag_ids).toEqual([]);
    expect(lastBody().conflict_ids).toEqual([]);
  });

  it("omits occurred_date and occurred_time when unknown", async () => {
    await createEvent({ ...input, occurred_date: undefined });
    expect("occurred_date" in lastBody()).toBe(false);
    expect("occurred_time" in lastBody()).toBe(false);
  });

  it("sends the subject point both-or-neither", async () => {
    await createEventRequest({ ...input, lat: undefined, lng: undefined });
    expect("lat" in lastBody()).toBe(false);
    expect("lng" in lastBody()).toBe(false);
    await createEventRequest(input);
    expect(lastBody().lat).toBe(48.5);
    expect(lastBody().lng).toBe(37.8);
  });
});

describe("the event write endpoints", () => {
  it.each([
    ["create", () => createEvent(input), "POST", "/events"],
    ["request", () => createEventRequest(input), "POST", "/events/requests"],
    ["request edit", () => updateEventRequest("e1", input), "PUT", "/events/e1/request"],
    ["version", () => saveVersion("e1", { ...input, version_no: 0 }), "POST", "/events/e1/versions"],
  ])("%s sends JSON to its endpoint", async (_name, write, method, path) => {
    await write();
    const [calledPath, calledMethod, body] = lastCall();
    expect(calledPath).toBe(path);
    expect(calledMethod).toBe(method);
    expect(Array.isArray(body.sources)).toBe(true);
  });

  it("carries a trimmed version note, and omits it when blank", async () => {
    await saveVersion("e1", { ...input, version_no: 1, note: "  moved the pin  " });
    expect(lastBody().note).toBe("moved the pin");
    await saveVersion("e1", { ...input, version_no: 1, note: "   " });
    expect("note" in lastBody()).toBe(false);
  });

  it("names the version the form was loaded at", async () => {
    await saveVersion("e1", { ...input, version_no: 0 });
    expect(lastBody().version_no).toBe(0);
  });

  it("encodes geolocator_invites as username objects when provided", async () => {
    await createEvent({ ...input, geolocator_invites: ["alice", "bob"] });
    expect(lastBody().geolocator_invites).toEqual([{ username: "alice" }, { username: "bob" }]);
    await createEvent({ ...input, geolocator_invites: [] });
    expect("geolocator_invites" in lastBody()).toBe(false);
  });

  it("includes optional OSA 0.3.0 event fields when provided", async () => {
    await createEvent({
      ...input,
      location_confidence: "probable",
      location_radius_m: 250,
      topics: ["Q110999040"],
      license: "CC-BY-4.0",
      proof_points: [{ role: "landmark", lat: 48.51, lng: 37.81, label: "Tower" }],
    });
    expect(lastBody()).toMatchObject({
      location_confidence: "probable",
      location_radius_m: 250,
      topics: ["Q110999040"],
      license: "CC-BY-4.0",
      proof_points: [{ role: "landmark", lat: 48.51, lng: 37.81, label: "Tower" }],
    });
  });
});
