import { beforeEach, describe, expect, it, vi } from "vitest";

const uploadSourceFile = vi.fn();
const uploadProofImage = vi.fn();

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  uploadSourceFile: (file: File) => uploadSourceFile(file),
  uploadProofImage: (file: File) => uploadProofImage(file),
}));

import {
  consumeSubmitHandoff,
  setSubmitHandoff,
  stageOsaEventToDraft,
  stageOsaSourcesToDraft,
} from "./osaHandoff";
import type { ParsedOsaEvent, ParsedOsaSource } from "./osaParser";
import type { Conflict, Tag } from "@/types";

const CONFLICT: Conflict = {
  id: "c1",
  name: "Russo-Ukrainian war",
  start_year: 2014,
  is_ongoing: true,
  tier: "major",
  wikidata_id: "Q110999040",
};

const TAGS: Tag[] = [
  { id: "t1", name: "Bridge" },
  { id: "t2", name: "Drone" },
];

beforeEach(() => {
  uploadSourceFile.mockReset();
  uploadProofImage.mockReset();
  window.sessionStorage.clear();
  consumeSubmitHandoff();
});

describe("submit handoff storage", () => {
  const sampleDraft = {
    title: "Bridge strike",
    lat: "48.5",
    lng: "35.1",
    sources: [],
    eventDate: "2026-05-01",
    eventTime: "",
    proof: "<p>Matched.</p>",
    tagIds: [],
    conflictIds: ["c1"],
    siteLinks: [],
  };

  it("stores and consumes a handoff once", () => {
    setSubmitHandoff({ draft: sampleDraft, label: "Loaded from sample.osa.zip", warnings: ["Note"] });

    const consumed = consumeSubmitHandoff();
    expect(consumed).toEqual({
      draft: sampleDraft,
      label: "Loaded from sample.osa.zip",
      warnings: ["Note"],
    });
    expect(consumeSubmitHandoff()).toBeNull();
  });

  it("falls back to sessionStorage and drops expired entries", () => {
    window.sessionStorage.setItem(
      "vidit:osa-submit-handoff",
      JSON.stringify({ draft: sampleDraft, label: "From storage", warnings: [], at: Date.now() }),
    );
    expect(consumeSubmitHandoff()?.label).toBe("From storage");

    window.sessionStorage.setItem(
      "vidit:osa-submit-handoff",
      JSON.stringify({
        draft: sampleDraft,
        label: "Expired",
        warnings: [],
        at: Date.now() - 20 * 60 * 1000,
      }),
    );
    expect(consumeSubmitHandoff()).toBeNull();
  });
});

describe("stageOsaEventToDraft and stageOsaSourcesToDraft", () => {
  it("stages bundled source and proof files and warns on missing or failed media", async () => {
    const sourceFile = new File([new Uint8Array([1, 2])], "clip.jpg", { type: "image/jpeg" });
    const proofFile = new File([new Uint8Array([3, 4])], "proof.png", { type: "image/png" });

    uploadSourceFile.mockResolvedValueOnce([
      {
        id: "up-src",
        kind: "image",
        purpose: "source",
        sha256: "aaa",
        original_sha256: null,
        mime: "image/jpeg",
        original_filename: "clip.jpg",
        storage_url: "https://cdn.test/src/up-src.jpg",
        expires_at: "2099-01-01T00:00:00Z",
      },
    ]);
    uploadProofImage.mockResolvedValueOnce([
      {
        id: "up-proof",
        kind: "image",
        purpose: "proof",
        sha256: "bbb",
        original_sha256: null,
        mime: "image/png",
        original_filename: "proof.png",
        storage_url: "https://cdn.test/proof/up-proof.png",
        expires_at: "2099-01-01T00:00:00Z",
      },
    ]);

    const bundledSource: ParsedOsaSource = {
      osaId: "s1",
      title: "Dashcam",
      captureDevice: "dashcam",
      capturedAt: null,
      capturePosition: { lat: 48.46, lng: 35.04 },
      isGraphic: true,
      links: [
        {
          url: "https://t.me/channel/1",
          postedAt: "2026-05-01T11:00:00Z",
          postedAtPrecision: "instant",
          snapshotUrl: "https://web.archive.org/web/1/https://t.me/channel/1",
          archivedAt: null,
          provider: "wayback",
        },
      ],
      tagNames: ["drone"],
      media: {
        sha256: "aaa",
        mime: "image/jpeg",
        kind: "image",
        filename: "clip.jpg",
        file: sourceFile,
        previewUrl: "blob:src",
      },
    };
    const missingMediaSource: ParsedOsaSource = {
      osaId: "s2",
      title: "Remote only",
      captureDevice: null,
      capturedAt: null,
      capturePosition: null,
      isGraphic: false,
      links: [],
      tagNames: [],
      media: {
        sha256: "ccc",
        mime: "video/mp4",
        kind: "video",
        filename: "missing.mp4",
        file: null,
        previewUrl: null,
      },
    };

    const event: ParsedOsaEvent = {
      osaId: "ev-1",
      title: "Bridge strike",
      coords: { lat: 48.4647, lng: 35.0462 },
      occurredDate: "2026-05-01",
      occurredTime: "10:15",
      topics: ["Q110999040"],
      matchedConflicts: [CONFLICT],
      tagNames: ["BRIDGE"],
      proofMarkdown: "Matched **pier**.",
      proofMedia: [
        {
          sha256: "bbb",
          mime: "image/png",
          kind: "image",
          filename: "proof.png",
          file: proofFile,
          previewUrl: "blob:proof",
        },
        {
          sha256: "ddd",
          mime: "image/png",
          kind: "image",
          filename: "unbundled.png",
          file: null,
          previewUrl: null,
        },
      ],
      sources: [
        {
          source: bundledSource,
          role: "direct",
          clips: [{ start_s: 3.5, end_s: 8.0 }],
          cameraPosition: { lat: 48.47, lng: 35.05 },
          capturedAt: "2026-05-01T10:15:00Z",
        },
        {
          source: missingMediaSource,
          role: "indirect",
          clips: null,
          cameraPosition: null,
          capturedAt: null,
        },
      ],
    };

    const handoff = await stageOsaEventToDraft(event, {
      fileName: "bridge.osa.zip",
      tags: TAGS,
      conflictId: "c2",
    });

    expect(handoff.label).toBe("Loaded from bridge.osa.zip");
    expect(handoff.draft.title).toBe("Bridge strike");
    expect(handoff.draft.lat).toBe("48.4647");
    expect(handoff.draft.lng).toBe("35.0462");
    expect(handoff.draft.conflictIds).toEqual(["c1", "c2"]);
    expect(handoff.draft.tagIds).toEqual(["t1"]);
    expect(handoff.draft.proof).toBe(
      '<p>Matched <strong>pier</strong>.</p><img src="https://cdn.test/proof/up-proof.png" alt="">',
    );
    expect(handoff.draft.sources).toHaveLength(2);
    expect(handoff.draft.sources[0].file).toMatchObject({
      state: "staged",
      upload: { id: "up-src" },
    });
    expect(handoff.draft.sources[0].captureLat).toBe("48.47");
    expect(handoff.draft.sources[0].clips).toEqual([{ start_s: 3.5, end_s: 8.0 }]);
    expect(handoff.draft.sources[1].clips).toBeNull();
    expect(handoff.draft.sources[0].capturedDate).toBe("2026-05-01");
    expect(handoff.draft.sources[0].capturedTime).toBe("10:15");
    expect(handoff.draft.sources[0].links[0].postedDate).toBe("2026-05-01");
    expect(handoff.draft.sources[0].links[0].postedTime).toBe("11:00");
    expect(handoff.draft.sources[0].tagIds).toEqual(["t2"]);
    expect(handoff.draft.sources[1].file).toBeNull();
    expect(handoff.warnings).toEqual([
      "Source media missing.mp4 was not bundled in this file. Upload it manually below.",
      "Proof image unbundled.png was not bundled in this file. Add it to the proof editor below.",
    ]);
  });

  it("stages sources-only packages into a fresh event draft", async () => {
    uploadSourceFile.mockRejectedValueOnce(new Error("upload failed"));
    const failingFile = new File([new Uint8Array([9])], "fail.jpg", { type: "image/jpeg" });

    const handoff = await stageOsaSourcesToDraft(
      [
        {
          osaId: "s1",
          title: "Clip one",
          captureDevice: "drone",
          capturedAt: null,
          capturePosition: null,
          isGraphic: false,
          links: [
            {
              url: "https://example.com/clip",
              postedAt: null,
              postedAtPrecision: "instant",
              snapshotUrl: null,
              archivedAt: null,
              provider: null,
            },
          ],
          tagNames: ["Drone"],
          media: {
            sha256: "eee",
            mime: "image/jpeg",
            kind: "image",
            filename: "fail.jpg",
            file: failingFile,
            previewUrl: "blob:fail",
          },
        },
      ],
      { fileName: "clips.osa.zip", tags: TAGS },
    );

    expect(handoff.label).toBe("Loaded from clips.osa.zip");
    expect(handoff.draft.title).toBe("");
    expect(handoff.draft.sources[0].role).toBe("direct");
    expect(handoff.draft.sources[0].tagIds).toEqual(["t2"]);
    expect(handoff.warnings).toEqual([
      "Could not stage media file fail.jpg. Upload it manually below.",
    ]);
  });
});
