import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import {
  isImportableLink,
  capturePositionInvalid,
  duplicatedDraft,
  firstSourceUrl,
  isEvidenceRole,
  SOURCE_ROLES,
  newSourceDraft,
  proofImagesFor,
  readOnlySource,
  restoredSourceDraft,
  sourceCreatePayload,
  sourceDraftFrom,
  sourceDraftFromExisting,
  sourceFloor,
  sourcesChanged,
  sourceWriteError,
  standaloneCreatePayload,
  uploadError,
  type SourceDraft,
} from "./sources";
import { BOB, OWNER, source, standaloneSourceItem } from "@/test/eventDetail";

const FILE = {
  id: "m1",
  role: "source" as const,
  kind: "image" as const,
  sha256: "0",
  storage_url: "https://cdn/x.jpg",
};

const STORED = source({
  id: "s1",
  capture_device: "drone",
  captured_at: "2026-05-09T15:40:27Z",
  capture_position: { lat: 48.1, lng: 37.9 },
  links: [
    {
      url: "https://t.me/c/1",
      posted_at: "2026-05-09T15:45:31Z",
      posted_at_precision: "instant",
      archived: {
        url: "https://archive.ph/abcde",
        provider: "archive_today",
        archived_at: "2026-06-01T00:00:00Z",
      },
    },
  ],
  tags: [{ id: "t1", name: "armor" }],
  media: FILE,
});

const linked = (url: string, patch: Partial<SourceDraft> = {}): SourceDraft => ({
  ...newSourceDraft(),
  links: [{ url, postedAt: "", snapshotUrl: "", stored: null }],
  ...patch,
});

describe("sourceCreatePayload", () => {
  it("posts a stored source back as it was, with its id, file and archived copy", () => {
    expect(sourceCreatePayload(sourceDraftFrom(STORED))).toEqual({
      id: "s1",
      source_id: null,
      title: "",
      role: "direct",
      capture_device: "drone",
      // An untouched instant keeps its seconds.
      captured_at: "2026-05-09T15:40:27Z",
      capture_position: { lat: 48.1, lng: 37.9 },
      is_graphic: false,
      links: [
        {
          url: "https://t.me/c/1",
          posted_at: "2026-05-09T15:45:31Z",
          posted_at_precision: "instant",
          snapshot_url: "https://archive.ph/abcde",
        },
      ],
      tag_ids: ["t1"],
      media_id: "m1",
      upload_id: null,
    });
  });

  it("posts an edited instant as typed, read as UTC", () => {
    const draft = { ...sourceDraftFrom(STORED), capturedAt: "2026-05-09T16:00" };
    expect(sourceCreatePayload(draft).captured_at).toBe("2026-05-09T16:00");
  });

  it("drops blank and repeated URLs, and a half-typed capture pair", () => {
    const draft = linked("https://t.me/c/1", { captureLat: "48.1", captureLng: "" });
    draft.links.push(
      { url: "  ", postedAt: "", snapshotUrl: "", stored: null },
      { url: " https://t.me/c/1 ", postedAt: "", snapshotUrl: "", stored: null }
    );
    const posted = sourceCreatePayload(draft);
    expect(posted.links.map((l) => l.url)).toEqual(["https://t.me/c/1"]);
    expect(posted.capture_position).toBeNull();
  });

  it("names a staged file by its upload and none while the upload runs", () => {
    const upload = {
      ...FILE,
      purpose: "source" as const,
      original_filename: null,
      id: "u1",
      expires_at: "2099-01-01T00:00:00Z",
    };
    expect(
      sourceCreatePayload(linked("https://t.me/c/1", { file: { state: "staged", upload } }))
    ).toMatchObject({ upload_id: "u1" });
    const running = sourceCreatePayload(
      linked("https://t.me/c/1", {
        captureDevice: "drone",
        file: { state: "uploading", file: new File(["x"], "x.png"), token: 1 },
      })
    );
    expect(running.upload_id).toBeNull();
    expect(running.media_id).toBeNull();
    // The capture device describes the source, file or not.
    expect(running.capture_device).toBe("drone");
  });

  it("drops an out-of-bounds capture pair, which the editor flags", () => {
    const draft = linked("https://t.me/c/1", {
      captureDevice: "drone",
      captureLat: "48.1",
      captureLng: "190",
    });
    expect(sourceCreatePayload(draft).capture_position).toBeNull();
    expect(capturePositionInvalid(draft)).toBe(true);
    expect(capturePositionInvalid({ ...draft, captureLng: "37.9" })).toBe(false);
    expect(capturePositionInvalid({ ...draft, captureLat: "", captureLng: "" })).toBe(false);
  });

  it("posts source_id without id when seeded from an existing source, and strips source_id on standalone payloads", () => {
    const own = standaloneSourceItem({
      id: "src-own",
      title: "Own drone clip",
      owner: OWNER,
      media: FILE,
    });
    const ownDraft = sourceDraftFromExisting(own, "direct");
    expect(ownDraft.sourceId).toBe("src-own");
    expect(readOnlySource(ownDraft, OWNER.username)).toBeNull();
    expect(sourceCreatePayload(ownDraft)).toMatchObject({
      id: null,
      source_id: "src-own",
      media_id: "m1",
      upload_id: null,
      role: "direct",
    });

    const other = standaloneSourceItem({
      id: "src-bob",
      title: "Bob clip",
      owner: BOB,
      media: FILE,
    });
    const otherDraft = sourceDraftFromExisting(other, "indirect");
    expect(otherDraft.sourceId).toBe("src-bob");
    expect(readOnlySource(otherDraft, OWNER.username)?.id).toBe("src-bob");
    expect(sourceCreatePayload(otherDraft)).toMatchObject({
      id: null,
      source_id: "src-bob",
      media_id: "m1",
      role: "indirect",
    });

    const standalonePayload = standaloneCreatePayload(ownDraft);
    expect("source_id" in standalonePayload).toBe(false);
    expect("id" in standalonePayload).toBe(false);
  });
});

describe("isEvidenceRole", () => {
  it("counts direct and indirect sources toward the floor, context ones not", () => {
    expect(SOURCE_ROLES.filter(isEvidenceRole)).toEqual(["direct", "indirect"]);
    expect(isEvidenceRole(null)).toBe(false);
  });
});

describe("sourceFloor", () => {
  it("reads a direct or indirect source with a file as evidence, and a context one not", () => {
    const withFile = linked("https://t.me/c/1", { file: { state: "stored", media: FILE } });
    expect(sourceFloor([withFile]).hasEvidenceFile).toBe(true);
    expect(sourceFloor([{ ...withFile, role: "context" }]).hasEvidenceFile).toBe(false);
  });

  it("allows a media-only source and flags one with neither URL nor file", () => {
    const mediaOnly = { ...newSourceDraft(), links: [], file: { state: "stored" as const, media: FILE } };
    expect(sourceFloor([mediaOnly])).toEqual({
      hasEvidenceFile: true,
      roleMissing: false,
      missingLink: false,
    });

    const bare = { ...newSourceDraft(), links: [], file: null };
    expect(sourceFloor([bare])).toEqual({
      hasEvidenceFile: false,
      roleMissing: false,
      missingLink: true,
    });
  });

  it("reports the role as the gap when a source holds a file and none is direct or indirect", () => {
    const withFile = linked("https://t.me/c/1", { file: { state: "stored", media: FILE } });
    expect(sourceFloor([{ ...withFile, role: null }]).roleMissing).toBe(true);
    expect(sourceFloor([{ ...withFile, role: "context" }]).roleMissing).toBe(true);
    expect(sourceFloor([withFile]).roleMissing).toBe(false);
    expect(sourceFloor([{ ...withFile, file: null, role: "direct" }]).roleMissing).toBe(false);
  });
});

describe("proofImagesFor", () => {
  const proof = { eventId: "e1", urls: ["https://cdn/proof/a.jpg", "https://cdn/proof/b.jpg"] };

  it("offers the proof images to an empty direct or indirect source while none holds a file", () => {
    const empty = newSourceDraft();
    expect(proofImagesFor(empty, [empty], proof)).toEqual(proof.urls);
    expect(proofImagesFor({ ...empty, role: "context" }, [empty], proof)).toEqual([]);
    expect(proofImagesFor(empty, [empty], undefined)).toEqual([]);
  });

  it("stops offering them once a direct or indirect source holds a file, except to the copy", () => {
    const filed = { ...newSourceDraft(), file: { state: "stored", media: FILE } } as SourceDraft;
    const empty = newSourceDraft();
    expect(proofImagesFor(empty, [filed, empty], proof)).toEqual([]);
    const upload = {
      id: "u1",
      kind: "image",
      purpose: "source",
      sha256: "0",
      original_filename: null,
      storage_url: "https://cdn/u1",
      expires_at: "2099-01-01T00:00:00Z",
    } as const;
    const copy = {
      ...newSourceDraft(),
      file: { state: "staged", upload, proof: proof.urls[1] },
    } as SourceDraft;
    expect(proofImagesFor(copy, [copy], proof)).toEqual(proof.urls);
  });
});

describe("restoredSourceDraft", () => {
  const now = Date.parse("2026-10-28T12:00:00Z");
  const upload = (expires_at: string) =>
    ({
      id: "u1",
      kind: "image",
      purpose: "source",
      sha256: "0",
      original_filename: "frame.jpg",
      storage_url: "https://cdn/u1",
      expires_at,
    }) as const;

  it("keeps the fields and a staged file under a fresh key", () => {
    const draft = {
      ...newSourceDraft(),
      title: "North angle",
      file: { state: "staged", upload: upload("2026-10-29T00:00:00Z") },
    } as SourceDraft;
    const restored = restoredSourceDraft(draft, now);
    expect(restored.key).not.toBe(draft.key);
    expect({ ...restored, key: draft.key }).toEqual(draft);
  });

  it("asks for a new pick of a file the reload cut or whose upload expired", () => {
    const cut = {
      ...newSourceDraft(),
      file: { state: "uploading", file: new File(["x"], "clip.mp4"), token: 1 },
    } as SourceDraft;
    expect(restoredSourceDraft(cut, now).file).toEqual({
      state: "failed",
      name: "clip.mp4",
      error: "The page reloaded before this file finished uploading. Pick it again.",
    });
    const expired = {
      ...newSourceDraft(),
      file: { state: "staged", upload: upload("2026-10-28T11:00:00Z") },
    } as SourceDraft;
    expect(restoredSourceDraft(expired, now).file).toEqual({
      state: "failed",
      name: "frame.jpg",
      error: "This file's upload expired. Pick it again.",
    });
  });
});

describe("sourcesChanged", () => {
  it("reads the seeded editors as unchanged", () => {
    expect(sourcesChanged([STORED], [sourceDraftFrom(STORED)])).toBe(false);
  });

  it("reads a moved field, a new copy, a new source or a removed one as a change", () => {
    const draft = sourceDraftFrom(STORED);
    expect(sourcesChanged([STORED], [{ ...draft, captureDevice: "satellite" }])).toBe(true);
    expect(
      sourcesChanged(
        [STORED],
        [{ ...draft, links: [{ ...draft.links[0], snapshotUrl: "https://archive.ph/other" }] }]
      )
    ).toBe(true);
    expect(sourcesChanged([STORED], [draft, newSourceDraft()])).toBe(true);
    expect(sourcesChanged([STORED], [])).toBe(true);
  });

  it("reads two sources swapped in the list as a change", () => {
    const other = { ...STORED, id: "s2" };
    const drafts = [sourceDraftFrom(STORED), sourceDraftFrom(other)];
    expect(sourcesChanged([STORED, other], drafts)).toBe(false);
    expect(sourcesChanged([STORED, other], [...drafts].reverse())).toBe(true);
  });

  it("reads a cleared graphic switch on a flagged source as no change", () => {
    const flagged = { ...STORED, is_graphic: true };
    expect(sourcesChanged([flagged], [{ ...sourceDraftFrom(flagged), isGraphic: false }])).toBe(
      false
    );
  });

  it("reads an attached existing sourceId draft as a change", () => {
    const attached = sourceDraftFromExisting(
      standaloneSourceItem({ id: "s1", owner: OWNER }),
      "direct",
    );
    expect(sourcesChanged([STORED], [attached])).toBe(true);
  });
});

describe("readOnlySource", () => {
  it("shows a source read-only when the event cites an earlier version or another analyst owns it", () => {
    expect(readOnlySource(sourceDraftFrom(source()), OWNER.username)).toBeNull();
    const pinned = source({ head_id: "s0", version_no: 1, current_version_no: 2 });
    expect(readOnlySource(sourceDraftFrom(pinned), OWNER.username)).toBe(pinned);
    const foreign = source({ owner: BOB });
    expect(readOnlySource(sourceDraftFrom(foreign), OWNER.username)).toBe(foreign);
    const ownerGone = source({ owner: null });
    expect(readOnlySource(sourceDraftFrom(ownerGone), OWNER.username)).toBe(ownerGone);
    expect(readOnlySource(newSourceDraft(), OWNER.username)).toBeNull();
  });
});

describe("duplicatedDraft", () => {
  it("swaps a read-only draft for an editor of the duplicate, in its place with its role", () => {
    const cited = { ...sourceDraftFrom(source({ id: "src-bob", owner: BOB })), role: "indirect" as const };
    const duplicate = {
      ...standaloneSourceItem({ id: "dup", owner: OWNER, duplicated_from_source_id: "src-bob" }),
      can_edit: true,
      can_delete: true,
      cited_events: [],
      cited_cases: [],
      versions: [],
      next_version_no: 2,
      citing_events: [],
    };
    const swapped = duplicatedDraft(cited, duplicate);
    expect(swapped).toMatchObject({
      key: cited.key,
      sourceId: "dup",
      role: "indirect",
      duplicatedFromSourceId: "src-bob",
      duplicatedFromUsername: "bob",
    });
    expect(readOnlySource(swapped, OWNER.username)).toBeNull();
  });
});

describe("sourceWriteError", () => {
  it("reads a source error code as its form sentence and leaves the rest to the server", () => {
    expect(sourceWriteError(new ApiError("x", 400, "upload_expired"))).toMatch(/expired/);
    expect(sourceWriteError(new ApiError("Something", 400, "invalid_state"))).toBeUndefined();
  });
});

describe("uploadError", () => {
  it("names the staging cap, and keeps any other refusal's own words", () => {
    expect(uploadError(new ApiError("x", 429, "too_many_uploads"))).toMatch(/too many staged files/);
    expect(uploadError(new ApiError("This file type is not allowed.", 400, "invalid_file"))).toBe(
      "This file type is not allowed."
    );
  });
});

describe("firstSourceUrl", () => {
  it("reads the first link of the first source that has one", () => {
    expect(firstSourceUrl({ sources: [source({ links: [] }), STORED] })).toBe("https://t.me/c/1");
    expect(firstSourceUrl({ sources: [] })).toBeNull();
  });
});

describe("isImportableLink", () => {
  it.each([
    ["https://twitter.com/someone/status/1790000000000000000?s=20", true],
    ["https://x.com/i/web/status/1790000000000000000", true],
    ["http://www.t.me/somechannel/12345?single", true],
    ["https://tiktok.com/@some.one_2/photo/7400000000000000001/", true],
    ["https://vm.tiktok.com/ZMabc123/", true],
    ["https://www.tiktok.com/t/ZTcode9/", true],
    ["https://example.com/article", false],
    ["https://x.com/someone", false],
    ["https://t.me/c/1234567890/42", false],
    ["https://t.me:8080/somechannel/12345", false],
    ["https://user:pass@t.me/somechannel/12345", false],
    ["https://www.tiktok.com/@someone", false],
    ["https://www.tiktok.com/embed/v2/7400000000000000001", false],
    ["https://evil.tiktok.com/ZMabc123/", false],
    ["https://vm.tiktok.com/a/b", false],
    ["not a url", false],
  ])("%s is %s", (url, importable) => {
    expect(isImportableLink(url)).toBe(importable);
  });
});
