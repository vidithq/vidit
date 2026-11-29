import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { caseRow, eventRow } from "@/test/case";
import { textHtml } from "@/test/richTextEditorStub";

import {
  addCaseSource,
  addEventToCase,
  addEventsToCase,
  collectableEventsBody,
  collectableEventsPath,
  caseEventsPath,
  caseHref,
  caseMetaSegments,
  casePoints,
  caseStepHref,
  clearSelectionHandoff,
  createCase,
  dedupeHeldEvents,
  deleteCase,
  eventCasesPath,
  fetchCaseSequence,
  newCaseFromSelectionHref,
  PICKER_ROW_LIMIT,
  pickerBrowsePath,
  READER_MAX_ITEMS,
  readerStep,
  readSelectionHandoff,
  removeCaseSource,
  removeEventFromCase,
  pickableFromDetail,
  searchPickableEvents,
  updateCase,
  userCasesPath,
  BULK_ADD_MAX_EVENTS,
  type PickableEvent,
} from "./cases";
import { apiFetch, apiFetchPage } from "./api";
import type { EventListItem } from "@/types";

vi.mock("./api", () => ({ apiFetch: vi.fn(), apiFetchPage: vi.fn() }));

const mockFetch = apiFetch as unknown as Mock;
const mockFetchPage = apiFetchPage as unknown as Mock;

/** The path and options of the last request. */
function lastCall(): [string, RequestInit] {
  return mockFetch.mock.calls.at(-1) as [string, RequestInit];
}

const CASE = caseRow();

const item = ({ id, ...over }: Partial<EventListItem> & Pick<EventListItem, "id">) =>
  eventRow(id, "Strike on the rail junction", over);

beforeEach(() => {
  mockFetch.mockResolvedValue(CASE);
});

describe("case paths", () => {
  it("escapes the id it puts in a path", () => {
    expect(caseHref("c 1")).toBe("/cases/c%201");
    expect(caseEventsPath("c 1", null)).toBe("/cases/c%201/events");
    expect(eventCasesPath("e/1")).toBe("/events/e%2F1/cases");
  });

  it("carries the cursor only past the first page", () => {
    expect(caseEventsPath("c1", null)).toBe("/cases/c1/events");
    expect(caseEventsPath("c1", "a b")).toBe(
      "/cases/c1/events?cursor=a%20b",
    );
  });

  it("asks the profile endpoint for the grid's own number of rows", () => {
    expect(userCasesPath("ana", 4)).toBe(
      "/users/ana/cases?limit=4",
    );
    expect(userCasesPath("a n/a", 4)).toBe(
      "/users/a%20n%2Fa/cases?limit=4",
    );
  });
});

describe("case writes", () => {
  // One request carrying every id, empty when none were picked, so a refusal on any id rolls back
  // the whole create.
  it.each([[[]], [["e1", "e2"]]])("opens a case holding the picked ids %j", async (ids) => {
    await createCase("March strikes", textHtml("Strikes through March."), ids);

    const [path, options] = lastCall();
    expect(path).toBe("/cases");
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body as string)).toEqual({
      title: "March strikes",
      description: textHtml("Strikes through March."),
      event_ids: ids,
    });
  });

  it("writes both details through one PATCH", async () => {
    await updateCase(
      "c1",
      "Operation reconstruction",
      textHtml("Every strike of the operation."),
    );

    const [path, options] = lastCall();
    expect(path).toBe("/cases/c1");
    expect(options.method).toBe("PATCH");
    expect(JSON.parse(options.body as string)).toEqual({
      title: "Operation reconstruction",
      description: textHtml("Every strike of the operation."),
    });
  });

  it("drops a case through DELETE", async () => {
    await deleteCase("c1");

    expect(lastCall()).toEqual(["/cases/c1", { method: "DELETE" }]);
  });

  it("puts an event on and takes it off the same address", async () => {
    await addEventToCase("c1", "e1");
    expect(lastCall()).toEqual([
      "/cases/c1/events/e1",
      { method: "PUT" },
    ]);

    await removeEventFromCase("c1", "e1");
    expect(lastCall()).toEqual([
      "/cases/c1/events/e1",
      { method: "DELETE" },
    ]);
  });

  it("adds and removes collected sources on a case", async () => {
    await addCaseSource("c1", { source_id: "s1" });
    expect(lastCall()).toEqual([
      "/cases/c1/sources",
      { method: "POST", body: JSON.stringify({ source_id: "s1" }) },
    ]);

    await removeCaseSource("c1", "s1");
    expect(lastCall()).toEqual(["/cases/c1/sources/s1", { method: "DELETE" }]);
  });
});

describe("the step link", () => {
  it("is the case's own page, carrying the step, 1-based", () => {
    expect(caseStepHref("c1", 1)).toBe("/cases/c1?step=1");
    expect(caseStepHref("c 1", 3)).toBe("/cases/c%201?step=3");
  });
});

describe("readerStep", () => {
  it("reads the step out of the query", () => {
    expect(readerStep("3", 12)).toBe(3);
  });

  it("opens on the first item when the link carries no step", () => {
    expect(readerStep(null, 12)).toBe(1);
  });

  it("clamps a step the case does not hold", () => {
    expect(readerStep("99", 12)).toBe(12);
    expect(readerStep("0", 12)).toBe(1);
    expect(readerStep("-4", 12)).toBe(1);
  });

  it("answers 1 for a value that is not a whole number of steps", () => {
    // A hand-edited or truncated link reads as step 1.
    expect(readerStep("two", 12)).toBe(1);
    expect(readerStep("2.5", 12)).toBe(1);
    expect(readerStep("", 12)).toBe(1);
  });

  it("answers 1 with nothing to step through", () => {
    expect(readerStep("3", 0)).toBe(1);
  });
});

describe("fetchCaseSequence", () => {
  const page = (items: EventListItem[], nextCursor: string | null) => ({
    items,
    nextCursor,
  });

  it("walks the cursor to the end and keeps the order it read", async () => {
    mockFetchPage
      .mockResolvedValueOnce(page([item({ id: "e1" })], "c2"))
      .mockResolvedValueOnce(page([item({ id: "e2" })], null));

    const items = await fetchCaseSequence("c1");

    expect(items.map((i) => i.id)).toEqual(["e1", "e2"]);
    expect(mockFetchPage.mock.calls.map((call) => call[0])).toEqual([
      "/cases/c1/events",
      "/cases/c1/events?cursor=c2",
    ]);
  });

  it("stops at the ceiling", async () => {
    const many = Array.from({ length: READER_MAX_ITEMS }, (_, i) =>
      item({ id: `e${i}` }),
    );
    mockFetchPage
      .mockResolvedValueOnce(page(many, "c2"))
      .mockResolvedValueOnce(page([item({ id: "over" })], null));

    expect(await fetchCaseSequence("c1")).toHaveLength(READER_MAX_ITEMS);
    // The walk stopped rather than reading the page behind the ceiling.
    expect(mockFetchPage).toHaveBeenCalledTimes(1);
  });
});

describe("caseMetaSegments", () => {
  it("counts the items and names the span they cover", () => {
    expect(caseMetaSegments(CASE)).toEqual([
      "5 events",
      "14 Mar 2026 to 16 Mar 2026",
    ]);
  });

  it("says one event in the singular", () => {
    expect(
      caseMetaSegments({ ...CASE, event_count: 1 }),
    ).toContain("1 event");
  });

  it("prints one day once rather than as a range from itself", () => {
    expect(
      caseMetaSegments({
        ...CASE,
        first_date: "2026-03-14",
        last_date: "2026-03-14",
      }),
    ).toEqual(["5 events", "14 Mar 2026"]);
  });

  it("states the count alone when the items carry no dates", () => {
    expect(
      caseMetaSegments({
        ...CASE,
        event_count: 0,
        first_date: null,
        last_date: null,
      }),
    ).toEqual(["0 events"]);
  });
});

describe("casePoints", () => {
  it("reads the pins off the rows the list already holds", () => {
    const points = casePoints([
      item({ id: "e1" }),
      item({ id: "e2", status: "detected" }),
    ]);

    // [id, lat, lng, occurred_date, added_date, detected]
    expect(points).toEqual([
      ["e1", 49.71, 37.616, "2026-03-14", "2026-03-14", 0],
      ["e2", 49.71, 37.616, "2026-03-14", "2026-03-14", 1],
    ]);
  });

  it("drops an item that carries no coordinates", () => {
    expect(casePoints([item({ id: "e1", coords: null })])).toEqual(
      [],
    );
  });
});

describe("the event picker's two sources", () => {
  it("browses the analyst's own collectable events, newest first", () => {
    // Owner-scoped, the two collectable statuses, and the block's row limit.
    expect(pickerBrowsePath("ana", null)).toBe(
      "/events?view=located&status=geolocated&status=detected&author=ana&limit=5",
    );
    expect(pickerBrowsePath("ana", "c2")).toBe(
      "/events?view=located&status=geolocated&status=detected&author=ana&limit=5&cursor=c2",
    );
  });

  it("sends a typed query to search, scoped the same way", async () => {
    mockFetch.mockResolvedValue({ hits: [], total: 0, cursor: null, query: "kakhovka" });

    await searchPickableEvents("ana", "kakhovka");

    const [path] = lastCall();
    const query = new URLSearchParams(path.split("?")[1]);
    expect(query.get("q")).toBe("kakhovka");
    expect(query.get("type")).toBe("event");
    expect(query.get("author")).toBe("ana");
    expect(query.getAll("status")).toEqual(["geolocated", "detected"]);
    expect(query.get("limit")).toBe(String(PICKER_ROW_LIMIT));
  });

  it("turns a hit into the row the browse list renders", async () => {
    mockFetch.mockResolvedValue({
      hits: [
        {
          type: "event",
          id: "e1",
          title: "Kakhovka dam",
          title_highlight: "Kakhovka dam",
          lat: 46.77,
          lng: 33.37,
          occurred_date: "2026-03-14",
          is_graphic: false,
          status: "detected",
          owner: { id: "u1", username: "ana", avatar_url: null },
          media: [],
          tags: [],
        },
      ],
      total: 62,
      cursor: null,
      query: "kakhovka",
    });

    const found = await searchPickableEvents("ana", "kakhovka");

    // The hit carries coordinates flat and a thumbnail list of at most one.
    expect(found.items).toEqual([
      {
        id: "e1",
        title: "Kakhovka dam",
        status: "detected",
        media: null,
        is_graphic: false,
        occurred_date: "2026-03-14",
        coords: { lat: 46.77, lng: 33.37 },
        tags: [],
      },
    ]);
    // The pre-cap count, so the picker can say what its list leaves out.
    expect(found.total).toBe(62);
  });
});

describe("pickableFromDetail", () => {
  it("turns an event's own read into the row both blocks render", () => {
    const detail = {
      id: "e1",
      title: "Kakhovka dam",
      status: "geolocated",
      media: [
        { id: "m1", storage_url: "https://media/one.jpg", kind: "image" },
        { id: "m2", storage_url: "https://media/two.jpg", kind: "image" },
      ],
      thumbnail: {
        id: "m1",
        storage_url: "https://media/one.jpg",
        kind: "image",
      },
      is_graphic: true,
      occurred_date: "2026-03-14",
      coords: { lat: 46.77, lng: 33.37 },
      tags: [{ id: "t1", name: "dam" }],
    } as unknown as Parameters<typeof pickableFromDetail>[0];

    // The card takes the detail's own picked `thumbnail`.
    expect(pickableFromDetail(detail)).toEqual({
      id: "e1",
      title: "Kakhovka dam",
      status: "geolocated",
      media: {
        id: "m1",
        storage_url: "https://media/one.jpg",
        kind: "image",
      },
      is_graphic: true,
      occurred_date: "2026-03-14",
      coords: { lat: 46.77, lng: 33.37 },
      tags: [{ id: "t1", name: "dam" }],
    });
  });

  it("tiles an event whose picture is a proof image", () => {
    // `media` carries source attachments alone: the picture is on `thumbnail`, else the create
    // page opens on an untiled row.
    const detail = {
      id: "e3",
      title: "Proof-only geolocation",
      status: "geolocated",
      media: [],
      thumbnail: {
        id: "p1",
        storage_url: "https://media/proof.jpg",
        kind: "image",
      },
      is_graphic: false,
      occurred_date: "2026-03-14",
      coords: { lat: 46.77, lng: 33.37 },
      tags: [],
    } as unknown as Parameters<typeof pickableFromDetail>[0];

    expect(pickableFromDetail(detail).media).toEqual({
      id: "p1",
      storage_url: "https://media/proof.jpg",
      kind: "image",
    });
  });

  it("carries no media for an event that has none", () => {
    const detail = {
      id: "e2",
      title: "Sourceless detection",
      status: "detected",
      media: [],
      thumbnail: null,
      is_graphic: false,
      occurred_date: null,
      coords: null,
      tags: [],
    } as unknown as Parameters<typeof pickableFromDetail>[0];

    expect(pickableFromDetail(detail).media).toBeNull();
  });
});

describe("the selection handoff to /cases/new", () => {
  const token = (href: string) =>
    new URL(href, "http://localhost").searchParams.get("selection") as string;

  beforeEach(() => {
    window.sessionStorage.clear();
    vi.useRealTimers();
  });

  it("parks the selection and its rows under a token, so no id list rides the URL", () => {
    // The bulk add's cap, each row with a picture and tags: the entry stays far under the few
    // megabytes `sessionStorage` holds.
    const ids = Array.from({ length: BULK_ADD_MAX_EVENTS }, (_, i) => `event-${i}`);
    const rows = ids.map((id) => ({
      id,
      title: "Strike on the rail junction near the eastern approach",
      status: "geolocated" as const,
      media: {
        id: `m-${id}`,
        storage_url: `https://media.example.com/sources/${id}/original.jpg`,
        kind: "image" as const,
        role: "source" as const,
        filename: "frame.jpg",
        mime_type: "image/jpeg",
        size_bytes: 123456,
      },
      is_graphic: false,
      occurred_date: "2026-03-14",
      coords: { lat: 49.71, lng: 37.616 },
      tags: [{ id: "t1", name: "rail" }],
    })) as unknown as PickableEvent[];
    const href = newCaseFromSelectionHref({
      target: { eventIds: ids },
      rows,
      count: ids.length,
      from: "/search?q=dam",
    });

    expect(href).toMatch(/^\/cases\/new\?selection=[\w-]+$/);
    expect(readSelectionHandoff(token(href))).toEqual({
      target: { eventIds: ids },
      rows,
      count: ids.length,
      from: "/search?q=dam",
    });
    const stored = window.sessionStorage.getItem(`vidit:case-selection:${token(href)}`);
    expect((stored ?? "").length).toBeLessThan(500_000);
  });

  it("reads a spent, stale or malformed handoff as missing", () => {
    const href = newCaseFromSelectionHref({
      target: { match: { q: "dam" } },
      rows: [],
      count: 4,
      from: "/search",
    });
    clearSelectionHandoff(token(href));
    expect(readSelectionHandoff(token(href))).toBeNull();

    vi.useFakeTimers({ now: new Date("2026-10-01T10:00:00Z"), toFake: ["Date"] });
    const old = newCaseFromSelectionHref({
      target: { eventIds: ["e1"] },
      rows: [],
      count: 1,
      from: "/",
    });
    vi.setSystemTime(new Date("2026-10-01T11:00:00Z"));
    expect(readSelectionHandoff(token(old))).toBeNull();
    vi.useRealTimers();

    window.sessionStorage.setItem("vidit:case-selection:bad", "{\"target\":{}}");
    expect(readSelectionHandoff("bad")).toBeNull();
    // An entry from before the rows rode along reads as missing too.
    window.sessionStorage.setItem(
      "vidit:case-selection:rowless",
      JSON.stringify({ target: { eventIds: ["e1"] }, count: 1, from: "/", at: Date.now() }),
    );
    expect(readSelectionHandoff("rowless")).toBeNull();
  });

  it("returns only to an in-app path", () => {
    const href = newCaseFromSelectionHref({
      target: { eventIds: ["e1"] },
      rows: [],
      count: 1,
      from: "//elsewhere.example/phish",
    });
    expect(readSelectionHandoff(token(href))?.from).toBe("/search");
  });
});

describe("a search match's bulk requests", () => {
  it("posts the match with the events taken off it", async () => {
    mockFetch.mockResolvedValue({ added: 1, skipped: { already_in_case: 0, not_collectable: 0 } });

    await addEventsToCase("c1", { match: { q: "dam", tags: ["flood"] }, excludeEventIds: ["e1"] });

    const [path, init] = lastCall();
    expect(path).toBe("/cases/c1/events");
    expect(JSON.parse(init.body as string)).toEqual({
      match: { q: "dam", filters: { tag: ["flood"] } },
      exclude_event_ids: ["e1"],
    });
  });

  it("pages the match's collectable events twenty at a time", () => {
    expect(collectableEventsPath(null)).toBe("/cases/collectable-events?limit=20");
    expect(collectableEventsPath("abc")).toBe("/cases/collectable-events?limit=20&cursor=abc");
    expect(JSON.parse(collectableEventsBody({ q: "dam" }))).toEqual({ q: "dam", filters: {} });
  });
});

describe("dedupeHeldEvents", () => {
  const row = (id: string) =>
    ({
      id,
      title: `Event ${id}`,
      status: "geolocated",
      media: null,
      is_graphic: false,
      occurred_date: "2026-03-14",
      coords: { lat: 49.71, lng: 37.616 },
      tags: [],
    }) as PickableEvent;

  it("deduplicates overlapping events between manual picks and matched rows and subtracts overlap from total", () => {
    const picked = [row("e1"), row("e2")];
    const matched = { rows: [row("e2"), row("e3")], total: 5 };
    const result = dedupeHeldEvents(picked, matched);

    expect(result.events.map((e) => e.id)).toEqual(["e1", "e2", "e3"]);
    // 2 picked + (5 matched total - 1 overlap) = 6 unique events.
    expect(result.count).toBe(6);
  });

  it("returns picks as-is without matched rows", () => {
    const picked = [row("e1")];
    expect(dedupeHeldEvents(picked)).toEqual({ events: picked, count: 1 });
  });
});
