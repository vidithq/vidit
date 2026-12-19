import { strToU8, zipSync } from "fflate";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  OsaParseError,
  evaluateOsaEventStatus,
  matchEventConflicts,
  osaMarkdownToEditorHtml,
  osaSourceLabel,
  parseOsaFile,
} from "./osaParser";
import type { Conflict } from "@/types";

const CONFLICTS: Conflict[] = [
  {
    id: "c1",
    name: "Russo-Ukrainian war",
    start_year: 2014,
    is_ongoing: true,
    tier: "major",
    wikidata_id: "Q110999040",
  },
  {
    id: "c2",
    name: "Sudanese civil war",
    start_year: 2023,
    is_ongoing: true,
    tier: "major",
    wikidata_id: "Q117716052",
  },
];

function makeJsonFile(doc: unknown, name = "sample.osa.json"): File {
  return new File([JSON.stringify(doc)], name, { type: "application/json" });
}

function makeZipFile(entries: Record<string, Uint8Array>, name = "sample.osa.zip"): File {
  const bytes = zipSync(entries);
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return new File([copy], name, { type: "application/zip" });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("parseOsaFile", () => {
  it("parses a single-event .osa.json document with EDTF time, topics, and unbundled media", async () => {
    const file = makeJsonFile({
      events: [
        {
          id: "ev-1",
          title: "Bridge strike",
          location: { lat: 48.4647, lng: 35.0462 },
          time: [
            { value: "2026-05-01T14:30:00Z/2026-05-01T15:00:00Z", role: "occurred" },
            { value: "2026-05-01", role: "observed", source: "src-1" },
            { value: "2026-05-01T14:31:00Z", role: "observed", source: "src-1" },
          ],
          topics: ["Q110999040"],
          tags: ["infrastructure"],
          sources: [{ id: "src-1", role: "direct" }],
          proof: {
            text: "Matched **bridge** pier.",
            points: [{ role: "camera", source: "src-1", lat: 48.465, lng: 35.047 }],
            media: [{ sha256: "aaaaaaaaaaaaaaaa", mime: "image/jpeg", filename: "proof.jpg" }],
          },
        },
      ],
      sources: [
        {
          id: "src-1",
          title: "Dashcam clip",
          capture_device: "dashcam",
          graphic: true,
          links: [
            {
              url: "https://t.me/channel/123",
              posted_at: "2026-05-01",
              archive: {
                url: "https://web.archive.org/web/20260501/https://t.me/channel/123",
                provider: "wayback",
                archived_at: "2026-05-01T15:00:00Z",
              },
            },
          ],
          media: { sha256: "bbbbbbbbbbbbbbbb", mime: "video/mp4", filename: "clip.mp4" },
        },
      ],
    });

    const pkg = await parseOsaFile(file, CONFLICTS);
    expect(pkg.kind).toBe("single-event");
    expect(pkg.isZip).toBe(false);
    expect(pkg.events).toHaveLength(1);
    const ev = pkg.events[0];
    expect(ev.title).toBe("Bridge strike");
    expect(ev.coords).toEqual({ lat: 48.4647, lng: 35.0462 });
    expect(ev.occurredDate).toBe("2026-05-01");
    expect(ev.occurredTime).toBe("14:30");
    expect(ev.matchedConflicts.map((c) => c.id)).toEqual(["c1"]);
    expect(ev.sources[0].cameraPosition).toEqual({ lat: 48.465, lng: 35.047 });
    expect(ev.sources[0].capturedAt).toBe("2026-05-01T14:31:00Z");
    expect(ev.sources[0].source.captureDevice).toBe("dashcam");
    expect(ev.sources[0].source.isGraphic).toBe(true);
    expect(ev.sources[0].source.links[0].postedAtPrecision).toBe("day");
    expect(ev.sources[0].source.links[0].provider).toBe("wayback");
    expect(ev.sources[0].source.media?.file).toBeNull();
    expect(ev.proofMedia[0].file).toBeNull();
    pkg.revoke();
  });

  it("extracts bundled files from .osa.zip and revokes object URLs", async () => {
    const createSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValueOnce("blob:source")
      .mockReturnValueOnce("blob:proof");
    const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    const doc = {
      events: [
        {
          id: "ev-1",
          title: "Depot fire",
          location: { lat: 48.5, lng: 35.1 },
          time: [{ value: "2026-05-02~", role: "occurred" }],
          topics: ["Q110999040"],
          sources: [{ id: "src-1", role: "direct" }],
          proof: {
            text: "Matched roofline.",
            media: [{ sha256: "1111111111111111", mime: "image/png", filename: "proof.png" }],
          },
        },
      ],
      sources: [
        {
          id: "src-1",
          title: "Phone photo",
          capture_device: "smartphone",
          links: [{ url: "https://example.com/1" }],
          media: { sha256: "2222222222222222", mime: "image/jpeg", filename: "source.jpg" },
        },
      ],
    };

    const zip = makeZipFile({
      "document.osa.json": strToU8(JSON.stringify(doc)),
      "files/2222222222222222.jpg": new Uint8Array([0xff, 0xd8, 0xff]),
      "files/1111111111111111.png": new Uint8Array([0x89, 0x50, 0x4e, 0x47]),
    });

    const pkg = await parseOsaFile(zip, CONFLICTS);
    expect(pkg.kind).toBe("single-event");
    expect(pkg.isZip).toBe(true);
    expect(pkg.events[0].occurredDate).toBe("2026-05-02");
    expect(pkg.events[0].occurredTime).toBeNull();
    expect(pkg.events[0].sources[0].source.media?.file?.name).toBe("source.jpg");
    expect(pkg.events[0].sources[0].source.media?.previewUrl).toBe("blob:source");
    expect(pkg.events[0].proofMedia[0].file?.name).toBe("proof.png");
    expect(pkg.events[0].proofMedia[0].previewUrl).toBe("blob:proof");
    expect(createSpy).toHaveBeenCalledTimes(2);

    const status = evaluateOsaEventStatus(pkg.events[0], null);
    expect(status.status).toBe("geolocated");
    expect(status.missing).toEqual([]);

    pkg.revoke();
    expect(revokeSpy).toHaveBeenCalledWith("blob:source");
    expect(revokeSpy).toHaveBeenCalledWith("blob:proof");
  });

  it("classifies cases, multi-event packages, and sources-only documents", async () => {
    const caseFile = makeJsonFile({
      cases: [
        {
          id: "case-1",
          title: "Northern dossier",
          description: "Summary",
          events: [{ id: "ev-1" }],
          sources: [{ id: "src-ev" }, { id: "src-case" }],
        },
      ],
      events: [
        {
          id: "ev-1",
          title: "Event one",
          location: { lat: 48.1, lng: 35.1 },
          time: [{ value: "2026-05-01" }],
          sources: [{ id: "src-ev", role: "direct" }],
        },
      ],
      sources: [
        {
          id: "src-ev",
          title: "Attached event footage",
          links: [{ url: "https://example.com/ev" }],
        },
        {
          id: "src-case",
          title: "Satellite lead",
          links: [{ url: "https://example.com/lead" }],
        },
        {
          id: "src-extra",
          title: "Unreferenced clip",
          links: [{ url: "https://example.com/extra" }],
        },
      ],
    });
    const casePkg = await parseOsaFile(caseFile);
    expect(casePkg.kind).toBe("case-or-multi");
    expect(casePkg.cases[0].dateSpan).toBe("1 May 2026");
    expect(casePkg.cases[0].sourceIds).toEqual(["src-case"]);
    expect(casePkg.unattachedSources.map((s) => s.osaId)).toEqual(["src-case", "src-extra"]);

    const multiFile = makeJsonFile({
      events: [
        { id: "ev-1", title: "One", location: { lat: 48.1, lng: 35.1 }, sources: [] },
        { id: "ev-2", title: "Two", location: { lat: 48.2, lng: 35.2 }, sources: [] },
      ],
      sources: [],
    });
    const multiPkg = await parseOsaFile(multiFile);
    expect(multiPkg.kind).toBe("case-or-multi");

    const sourcesOnly = makeJsonFile({
      events: [],
      sources: [{ id: "s1", links: [{ url: "https://t.me/channel/99" }] }],
    });
    const sourcesPkg = await parseOsaFile(sourcesOnly);
    expect(sourcesPkg.kind).toBe("sources-only");
    expect(sourcesPkg.sources).toHaveLength(1);
  });

  it("throws OsaParseError on malformed or empty inputs", async () => {
    await expect(
      parseOsaFile(new File(["not json"], "bad.osa.json", { type: "application/json" })),
    ).rejects.toThrow(OsaParseError);

    await expect(
      parseOsaFile(new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x00])], "bad.osa.zip")),
    ).rejects.toThrow(OsaParseError);

    const noDocZip = makeZipFile({ "readme.txt": strToU8("hi") });
    await expect(parseOsaFile(noDocZip)).rejects.toThrow("document.osa.json");

    await expect(
      parseOsaFile(makeJsonFile({ events: [], sources: [], cases: [] })),
    ).rejects.toThrow("no events, cases, or sources");
  });
});

describe("evaluateOsaEventStatus", () => {
  it("recalculates status when default conflict fills a missing conflict", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:img");
    const doc = {
      events: [
        {
          id: "ev-1",
          title: "No topic yet",
          location: { lat: 48.5, lng: 35.1 },
          sources: [{ id: "src-1", role: "indirect" }],
          proof: {
            text: "Matched.",
            media: [{ sha256: "aaaa", mime: "image/png", filename: "p.png" }],
          },
        },
      ],
      sources: [
        {
          id: "src-1",
          links: [{ url: "https://example.com/1" }],
          media: { sha256: "bbbb", mime: "image/jpeg", filename: "s.jpg" },
        },
      ],
    };
    const zip = makeZipFile({
      "document.osa.json": strToU8(JSON.stringify(doc)),
      "files/aaaa.png": new Uint8Array([1, 2, 3]),
      "files/bbbb.jpg": new Uint8Array([4, 5, 6]),
    });

    const pkg = await parseOsaFile(zip);
    const withoutDefault = evaluateOsaEventStatus(pkg.events[0], null);
    expect(withoutDefault.status).toBe("draft");
    expect(withoutDefault.missing).toEqual(["Missing conflict"]);

    const withDefault = evaluateOsaEventStatus(pkg.events[0], CONFLICTS[0]);
    expect(withDefault.status).toBe("geolocated");
    expect(withDefault.missing).toEqual([]);
    expect(withDefault.conflictNames).toEqual(["Russo-Ukrainian war (2014-present)"]);

    const rematched = matchEventConflicts({ ...pkg.events[0], topics: ["Q117716052"] }, CONFLICTS);
    expect(rematched.matchedConflicts.map((c) => c.id)).toEqual(["c2"]);
  });

  it("flags missing coordinates, context-only sources, and unbundled proof media", async () => {
    const file = makeJsonFile({
      events: [
        {
          id: "ev-1",
          title: "Incomplete",
          sources: [{ id: "src-ctx", role: "context" }],
        },
      ],
      sources: [
        {
          id: "src-ctx",
          links: [{ url: "https://example.com/ctx" }],
          media: { sha256: "cccc", mime: "image/jpeg", filename: "ctx.jpg" },
        },
      ],
    });
    const pkg = await parseOsaFile(file);
    const readiness = evaluateOsaEventStatus(pkg.events[0], null);
    expect(readiness.status).toBe("draft");
    expect(readiness.missing).toEqual([
      "Missing coordinates",
      "Missing conflict",
      "Missing source file",
      "Missing proof image",
    ]);
  });

  it("reports a missing source role when a bundled file has no direct or indirect role", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:img");
    const doc = {
      events: [
        {
          id: "ev-1",
          title: "No role",
          location: { lat: 48.5, lng: 35.1 },
          sources: [{ id: "src-1" }],
        },
      ],
      sources: [
        {
          id: "src-1",
          links: [{ url: "https://example.com/1" }],
          media: { sha256: "bbbb", mime: "image/jpeg", filename: "s.jpg" },
        },
      ],
    };
    const zip = makeZipFile({
      "document.osa.json": strToU8(JSON.stringify(doc)),
      "files/bbbb.jpg": new Uint8Array([4, 5, 6]),
    });
    const pkg = await parseOsaFile(zip);
    expect(evaluateOsaEventStatus(pkg.events[0], null).missing).toContain("Missing source role");
  });

  it("reports a missing source file when no source carries one", async () => {
    const file = makeJsonFile({
      events: [{ id: "ev-1", title: "No file", sources: [{ id: "src-1", role: "direct" }] }],
      sources: [{ id: "src-1", links: [{ url: "https://example.com/a" }] }],
    });
    const pkg = await parseOsaFile(file);
    expect(evaluateOsaEventStatus(pkg.events[0], null).missing).toContain("Missing source file");
  });
});

describe("osaSourceLabel and osaMarkdownToEditorHtml", () => {
  it("picks title, hostname, filename, then fallback for source labels", () => {
    const base = {
      osaId: "s1",
      title: "",
      captureDevice: null,
      capturedAt: null,
      capturePosition: null,
      isGraphic: false,
      links: [],
      tagNames: [],
      media: null,
    };
    expect(osaSourceLabel({ ...base, title: "Named source" })).toBe("Named source");
    expect(
      osaSourceLabel({
        ...base,
        links: [
          {
            url: "https://www.t.me/channel/1",
            postedAt: null,
            postedAtPrecision: "instant",
            snapshotUrl: null,
            archivedAt: null,
            provider: null,
          },
        ],
      }),
    ).toBe("t.me");
    expect(
      osaSourceLabel({
        ...base,
        media: {
          sha256: "aa",
          mime: "image/png",
          kind: "image",
          filename: "frame.png",
          file: null,
          previewUrl: null,
        },
      }),
    ).toBe("frame.png");
    expect(osaSourceLabel(base)).toBe("Untitled source");
  });

  it("converts OSA markdown blocks, inline marks, and staged image URLs safely", () => {
    const html = osaMarkdownToEditorHtml(
      [
        "# Overview",
        "### Details",
        "Matched **tower**, *road*, ~~old~~, `ref`, and [link](https://example.com/a) <script>.",
        "- First point\n- Second point",
      ].join("\n\n"),
      ["https://cdn.test/proof/1.png"],
    );

    expect(html).toBe(
      '<h2>Overview</h2>' +
        '<h3>Details</h3>' +
        '<p>Matched <strong>tower</strong>, <em>road</em>, <s>old</s>, <code>ref</code>, and ' +
        '<a href="https://example.com/a">link</a> &lt;script&gt;.</p>' +
        '<ul><li>First point</li><li>Second point</li></ul>' +
        '<img src="https://cdn.test/proof/1.png" alt="">',
    );
  });
});
