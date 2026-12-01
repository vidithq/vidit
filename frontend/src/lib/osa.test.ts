import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import {
  OsaImportError,
  buildCaseOsaPath,
  buildEventOsaPath,
  buildEventsOsaPath,
  buildSourceOsaPath,
  downloadCaseOsa,
  downloadEventOsa,
  downloadEventsOsa,
  downloadSourceOsa,
  importOsaFile,
  isEventOsaExportable,
  isOsaImportFile,
  osaFileSizeRefusal,
  parseContentDispositionFilename,
} from "./osa";
import { eventDetail, source } from "@/test/eventDetail";

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("URL", {
    ...URL,
    createObjectURL: vi.fn(() => "blob:osa-test"),
    revokeObjectURL: vi.fn(),
  });
  document.cookie = "";
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("parseContentDispositionFilename", () => {
  it("reads quoted, unquoted, and RFC 5987 UTF-8 filenames", () => {
    expect(parseContentDispositionFilename('attachment; filename="event-e1.osa.json"')).toBe(
      "event-e1.osa.json",
    );
    expect(parseContentDispositionFilename("attachment; filename=case-c1.osa.zip")).toBe(
      "case-c1.osa.zip",
    );
    expect(
      parseContentDispositionFilename(
        "attachment; filename=\"fallback.json\"; filename*=UTF-8''my%20case.osa.zip",
      ),
    ).toBe("my case.osa.zip");
    expect(parseContentDispositionFilename('attachment; filename="../../secret.osa.json"')).toBe(
      "secret.osa.json",
    );
    expect(parseContentDispositionFilename(null)).toBeNull();
  });
});

describe("OSA path builders", () => {
  it("builds event, case, and source export paths", () => {
    expect(buildEventOsaPath("e1", "json")).toBe("/events/e1/osa?format=json");
    expect(buildEventOsaPath("e1", "zip")).toBe("/events/e1/osa?format=zip");
    expect(buildCaseOsaPath("c1", "json")).toBe("/cases/c1/osa?format=json");
    expect(buildCaseOsaPath("c1", "zip")).toBe("/cases/c1/osa?format=zip");
    expect(buildSourceOsaPath("s1", "json")).toBe("/sources/s1/osa?format=json");
    expect(buildSourceOsaPath("s1", "zip")).toBe("/sources/s1/osa?format=zip");
  });

  it("serializes browse filters, search query, bbox, conflictIds, and selection ids", () => {
    const path = buildEventsOsaPath("zip", {
      q: "  bridge  ",
      bbox: "30,48,32,50",
      ids: ["e1", "e2"],
      conflictIds: ["cid-1"],
      conflicts: ["Russo-Ukrainian war"],
      tags: ["drone", "rail"],
      captureDevices: ["uav"],
      author: "ana",
      eventFrom: "2026-01-01",
      eventTo: "2026-06-01",
      show: ["geolocated", "site"],
    });
    const query = new URLSearchParams(path.split("?")[1]);
    expect(path.startsWith("/events/osa?")).toBe(true);
    expect(query.get("format")).toBe("zip");
    expect(query.get("q")).toBe("bridge");
    expect(query.get("bbox")).toBe("30,48,32,50");
    expect(query.getAll("ids")).toEqual(["e1", "e2"]);
    expect(query.getAll("conflict_id")).toEqual(["cid-1"]);
    expect(query.getAll("conflict")).toEqual(["Russo-Ukrainian war"]);
    expect(query.getAll("tag")).toEqual(["drone", "rail"]);
    expect(query.getAll("capture_device")).toEqual(["uav"]);
    expect(query.get("author")).toBe("ana");
    expect(query.get("occurred_date_from")).toBe("2026-01-01");
    expect(query.get("occurred_date_to")).toBe("2026-06-01");
    expect(query.getAll("status")).toEqual(["geolocated"]);
  });
});

describe("predicates", () => {
  it("checks whether an event has coordinates and an exportable source", () => {
    expect(isEventOsaExportable(eventDetail("e1", "With link"))).toBe(true);
    expect(isEventOsaExportable(eventDetail("e1", "No coords", { coords: null }))).toBe(false);
    expect(isEventOsaExportable(eventDetail("e1", "No sources", { sources: [] }))).toBe(false);
    expect(
      isEventOsaExportable(
        eventDetail("e1", "Empty source", { sources: [source({ links: [], media: null })] }),
      ),
    ).toBe(false);
  });

  it("checks accepted OSA import filenames and MIME types", () => {
    expect(isOsaImportFile({ name: "doc.osa.json", type: "" })).toBe(true);
    expect(isOsaImportFile({ name: "pack.osa.zip", type: "" })).toBe(true);
    expect(isOsaImportFile({ name: "raw", type: "application/json" })).toBe(true);
    expect(isOsaImportFile({ name: "notes.txt", type: "text/plain" })).toBe(false);
  });

  it("refuses a file over the import limit and names the limit in MiB", () => {
    const MIB = 1024 * 1024;
    expect(osaFileSizeRefusal({ name: "pack.osa.zip", size: 100 * MIB })).toBeNull();
    expect(osaFileSizeRefusal({ name: "pack.osa.zip", size: 100 * MIB + 1 })).toBe(
      "This package is over the 100 MiB import limit.",
    );
    expect(osaFileSizeRefusal({ name: "doc.osa.json", size: 10 * MIB })).toBeNull();
    expect(osaFileSizeRefusal({ name: "doc.osa.json", size: 10 * MIB + 1 })).toBe(
      "This file is over the 10 MiB import limit.",
    );
  });
});

describe("OSA download helpers", () => {
  it("downloads with credentials and uses the Content-Disposition filename", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchMock.mockResolvedValue(
      new Response('{"$schema":"https://open-geolocation.org/osa/schemas/0.5.0/document.schema.json"}', {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          "Content-Disposition": 'attachment; filename="event-e1.osa.json"',
        },
      }),
    );

    const filename = await downloadEventOsa("e1", "json");

    expect(filename).toBe("event-e1.osa.json");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/\/events\/e1\/osa\?format=json$/),
      expect.objectContaining({ credentials: "include" }),
    );
    expect(click).toHaveBeenCalledTimes(1);
    expect(click.mock.contexts[0]).toMatchObject({ href: "blob:osa-test" });
  });

  it("checks a ZIP export, aborts its body, and hands the API URL to the browser", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const blob = vi.spyOn(Response.prototype, "blob");
    fetchMock.mockResolvedValue(
      new Response(new Uint8Array([0x50, 0x4b, 3, 4]), {
        status: 200,
        headers: {
          "Content-Type": "application/zip",
          "Content-Disposition": 'attachment; filename="vidit-events.osa.zip"',
        },
      }),
    );

    expect(await downloadEventsOsa("zip", { ids: ["e1"] })).toBe("vidit-events.osa.zip");

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.signal?.aborted).toBe(true);
    expect(blob).not.toHaveBeenCalled();
    expect(click).toHaveBeenCalledTimes(1);
    expect(click.mock.contexts[0]).toMatchObject({ href: url });
    expect(url).toMatch(/\/events\/osa\?format=zip&ids=e1$/);
  });

  it("keeps a ZIP export error readable and does not start a download", async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            code: "no_exportable_events",
            message: "No exportable events match the requested filters.",
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(downloadEventsOsa("zip")).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      code: "no_exportable_events",
    });
    expect(click).not.toHaveBeenCalled();
  });

  it("falls back to a sensible filename when Content-Disposition is absent", async () => {
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchMock.mockImplementation(() =>
      Promise.resolve(new Response(new Uint8Array([1, 2]), { status: 200 })),
    );

    expect(await downloadCaseOsa("c1", "zip")).toBe("case-c1.osa.zip");
    expect(await downloadSourceOsa("s1", "json")).toBe("source-s1.osa.json");
    expect(await downloadEventsOsa("json", { ids: ["e1"] })).toBe("vidit-events.osa.json");
  });

  it("surfaces coded export errors as readable ApiErrors", async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            code: "no_exportable_events",
            message: "No exportable events match the requested filters.",
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(downloadEventsOsa("json")).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      code: "no_exportable_events",
      message: "No exportable events match the requested filters.",
    });
  });

  it("maps network failures to ApiError with status 0", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    await expect(downloadEventOsa("e1", "json")).rejects.toBeInstanceOf(ApiError);
  });
});

describe("importOsaFile", () => {
  it("uploads FormData with CSRF header and optional conflict_id", async () => {
    document.cookie = "vidit_csrf=csrf-token-123";
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          events: { created: 1, updated: 0, skipped: 0 },
          cases: { created: 0, updated: 0, skipped: 0 },
          sources: { created: 1, reused: 0 },
          warnings: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const file = new File(
      ['{"$schema":"https://open-geolocation.org/osa/schemas/0.5.0/document.schema.json"}'],
      "sample.osa.json",
      { type: "application/json" },
    );
    const result = await importOsaFile(file, { conflictId: "conf-1" });

    expect(result.events?.created).toBe(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/osa\/import$/);
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-token-123");
    const form = init.body as FormData;
    expect(form.get("file")).toBe(file);
    expect(form.get("conflict_id")).toBe("conf-1");
  });

  it("throws OsaImportError with structured validation issues on 422", async () => {
    fetchMock.mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            code: "invalid_osa_document",
            message: "Missing required property 'events'",
            errors: [
              { code: "osa_package_document", path: [], message: "Missing document" },
              { code: "required", path: ["events"], message: "Missing required property 'events'" },
              {
                code: "required",
                path: ["events", "0", "title"],
                message: "Missing title",
              },
              {
                code: "ref",
                path: ["events", "0", "sources", "0"],
                message: "Unknown source id",
              },
              { code: "schema", path: "$.legacy", message: "Legacy string path" },
            ],
          },
        }),
        { status: 422, headers: { "Content-Type": "application/json" } },
      ),
    );

    const file = new File(["{}"], "broken.osa.json", { type: "application/json" });
    try {
      await importOsaFile(file);
      expect.unreachable("expected importOsaFile to throw");
    } catch (err) {
      expect(err).toBeInstanceOf(OsaImportError);
      const importErr = err as OsaImportError;
      expect(importErr.code).toBe("invalid_osa_document");
      expect(importErr.issues).toEqual([
        { code: "osa_package_document", path: "$", message: "Missing document" },
        { code: "required", path: "$.events", message: "Missing required property 'events'" },
        { code: "required", path: "$.events[0].title", message: "Missing title" },
        { code: "ref", path: "$.events[0].sources[0]", message: "Unknown source id" },
        { code: "schema", path: "$.legacy", message: "Legacy string path" },
      ]);
    }
  });
});
