import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import {
  blankLink,
  isAssistLink,
  isImportableLink,
  capturePositionInvalid,
  duplicatedDraft,
  firstSourceUrl,
  isEvidenceRole,
  modifiedOwnedSourceIds,
  SOURCE_ROLES,
  newSourceDraft,
  proofImagesFor,
  readOnlySource,
  restoredSourceDraft,
  seedCapturedDateTime,
  sourceContentChanged,
  sourceCreatePayload,
  sourceDraftFrom,
  sourceDraftFromExisting,
  sourceFloor,
  sourcesChanged,
  sourceWriteError,
  createSourcePayload,
  uploadError,
  withSourcePublishEventIds,
  type SourceDraft,
} from "./sources";
import { BOB, OWNER, source, sourceListItem } from "@/test/eventDetail";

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
  links: [{ ...blankLink(), url }],
  ...patch,
});

describe("sourceCreatePayload", () => {
  it("posts a stored source back as it was, with its id, file and archived copy", () => {
    expect(sourceCreatePayload(sourceDraftFrom(STORED))).toEqual({
      id: "s1",
      source_id: null,
      title: "",
      role: "direct",
      clips: null,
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
    const draft = { ...sourceDraftFrom(STORED), capturedDate: "2026-05-09", capturedTime: "16:00" };
    expect(sourceCreatePayload(draft).captured_at).toBe("2026-05-09T16:00");
  });

  it("posts a date-only posted date at midnight UTC with day precision, and date+time with instant precision", () => {
    const dayOnly = linked("https://t.me/c/1");
    dayOnly.links[0].postedDate = "2026-05-09";
    expect(sourceCreatePayload(dayOnly).links[0]).toEqual({
      url: "https://t.me/c/1",
      posted_at: "2026-05-09T00:00:00Z",
      posted_at_precision: "day",
      snapshot_url: null,
    });

    const withTime = linked("https://t.me/c/1");
    withTime.links[0].postedDate = "2026-05-09";
    withTime.links[0].postedTime = "14:25";
    expect(sourceCreatePayload(withTime).links[0]).toEqual({
      url: "https://t.me/c/1",
      posted_at: "2026-05-09T14:25",
      posted_at_precision: "instant",
      snapshot_url: null,
    });
  });

  it("posts a date-only captured date as midnight UTC, and seeds midnight UTC without a time", () => {
    const dayOnly = linked("https://t.me/c/1", { capturedDate: "2026-05-09", capturedTime: "" });
    expect(sourceCreatePayload(dayOnly).captured_at).toBe("2026-05-09T00:00:00Z");

    expect(seedCapturedDateTime("2026-05-09T00:00:00Z")).toEqual({
      capturedDate: "2026-05-09",
      capturedTime: "",
    });
    expect(seedCapturedDateTime("2026-05-09T15:40:27Z")).toEqual({
      capturedDate: "2026-05-09",
      capturedTime: "15:40",
    });
  });

  it("round-trips untouched day-precision links and midnight captured dates without marking a change", () => {
    const daySource = source({
      id: "s-day",
      captured_at: "2026-05-09T00:00:00Z",
      links: [
        {
          url: "https://t.me/c/1",
          posted_at: "2026-05-08T00:00:00Z",
          posted_at_precision: "day",
          archived: null,
        },
      ],
    });
    const draft = sourceDraftFrom(daySource);
    expect(draft.capturedDate).toBe("2026-05-09");
    expect(draft.capturedTime).toBe("");
    expect(draft.links[0].postedDate).toBe("2026-05-08");
    expect(draft.links[0].postedTime).toBe("");
    expect(sourceCreatePayload(draft)).toMatchObject({
      captured_at: "2026-05-09T00:00:00Z",
      links: [
        {
          url: "https://t.me/c/1",
          posted_at: "2026-05-08T00:00:00Z",
          posted_at_precision: "day",
        },
      ],
    });
    expect(sourcesChanged([daySource], [draft])).toBe(false);
  });

  it("drops blank and repeated URLs, and a half-typed capture pair", () => {
    const draft = linked("https://t.me/c/1", { captureLat: "48.1", captureLng: "" });
    draft.links.push(
      { ...blankLink(), url: "  " },
      { ...blankLink(), url: " https://t.me/c/1 " }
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
    const own = sourceListItem({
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

    const other = sourceListItem({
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

    const standalonePayload = createSourcePayload(ownDraft);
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

  it("migrates legacy capturedAt and postedAt drafts and strips the legacy keys", () => {
    const legacy: Record<string, unknown> = {
      ...newSourceDraft(),
      capturedAt: "2026-05-09T15:40",
      storedCapturedAt: "2026-05-09T15:40:27Z",
      links: [
        {
          url: "https://t.me/c/1",
          postedAt: "2026-05-08T00:00",
          snapshotUrl: "",
          stored: {
            url: "https://t.me/c/1",
            postedAt: "2026-05-08T00:00:00Z",
            postedAtPrecision: "day" as const,
            archived: null,
          },
        },
        {
          url: "https://t.me/c/2",
          postedAt: "2026-05-09T11:20",
          snapshotUrl: "",
          stored: {
            url: "https://t.me/c/2",
            postedAt: "2026-05-09T11:20:45Z",
            postedAtPrecision: "instant" as const,
            archived: null,
          },
        },
      ],
    };
    delete legacy.capturedDate;
    delete legacy.capturedTime;

    const restored = restoredSourceDraft(legacy as unknown as SourceDraft, now);
    expect(restored.capturedDate).toBe("2026-05-09");
    expect(restored.capturedTime).toBe("15:40");
    expect("capturedAt" in restored).toBe(false);
    expect(restored.links[0].postedDate).toBe("2026-05-08");
    expect(restored.links[0].postedTime).toBe("");
    expect("postedAt" in restored.links[0]).toBe(false);
    expect(restored.links[1].postedDate).toBe("2026-05-09");
    expect(restored.links[1].postedTime).toBe("11:20");
    expect("postedAt" in restored.links[1]).toBe(false);

    // Midnight storedCapturedAt migrates with an empty capturedTime when untouched.
    const midnightLegacy: Record<string, unknown> = {
      ...newSourceDraft(),
      capturedAt: "2026-05-09T00:00",
      storedCapturedAt: "2026-05-09T00:00:00Z",
    };
    delete midnightLegacy.capturedDate;
    delete midnightLegacy.capturedTime;
    const restoredMidnight = restoredSourceDraft(midnightLegacy as unknown as SourceDraft, now);
    expect(restoredMidnight.capturedDate).toBe("2026-05-09");
    expect(restoredMidnight.capturedTime).toBe("");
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
      sourceListItem({ id: "s1", owner: OWNER }),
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
      ...sourceListItem({ id: "dup", owner: OWNER, duplicated_from_source_id: "src-bob" }),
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
    ["https://www.facebook.com/reel/1152582827384984", true],
    ["https://www.facebook.com/watch/?v=1720193052961298", true],
    ["https://www.facebook.com/UkrainianSOF/posts/pfbid01Bhuj4gMeUMkfJstRsFE65Bj376", true],
    ["https://www.facebook.com/photo?fbid=713534218411935", true],
    ["https://www.facebook.com/share/r/1EVZM42Dg2", true],
    ["https://fb.watch/FyzbuXC3fe/", true],
    ["https://www.facebook.com/groups/newch.news/permalink/4258251871125025", true],
    ["https://www.facebook.com/permalink.php?story_fbid=pfbid01abc1234567890&id=12345", true],
    ["https://www.facebook.com/UkrainianSOF", false],
    ["https://www.facebook.com/login/posts/12345", false],
    ["https://www.facebook.com/watch/?v=notdigits", false],
    ["https://www.facebook.com/photo?fbid=notdigits", false],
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

describe("isAssistLink", () => {
  it.each([
    ["https://twitter.com/someone/status/1790000000000000000?s=20", true],
    ["https://t.me/somechannel/12345?single", true],
    ["https://t.me/c/1234567890/42", false],
    ["https://tiktok.com/@some.one_2/photo/7400000000000000001/", true],
    ["https://vm.tiktok.com/ZMabc123/", true],
    ["https://www.facebook.com/reel/1152582827384984", true],
    ["https://www.facebook.com/UkrainianSOF/posts/pfbid01Bhuj4gMeUMkfJstRsFE65Bj376", true],
    ["https://fb.watch/FyzbuXC3fe/", true],
    ["https://www.facebook.com/UkrainianSOF", false],
    ["https://bsky.app/profile/someone.bsky.social/post/3kabc", false],
    ["https://example.com/article", false],
  ])("%s is %s", (url, accepted) => {
    expect(isAssistLink(url)).toBe(accepted);
  });
});

describe("sourceContentChanged", () => {
  it("treats an untouched draft or role and graphic-only edits as unchanged content", () => {
    const draft = sourceDraftFrom(STORED);
    expect(sourceContentChanged(STORED, draft)).toBe(false);
    expect(sourceContentChanged(STORED, { ...draft, role: "indirect", isGraphic: true })).toBe(
      false,
    );
  });

  it("detects edits to content fields, links, tags, and files", () => {
    const draft = sourceDraftFrom(STORED);
    expect(sourceContentChanged(STORED, { ...draft, title: "Updated title" })).toBe(true);
    expect(sourceContentChanged(STORED, { ...draft, captureDevice: "smartphone" })).toBe(true);
    expect(sourceContentChanged(STORED, { ...draft, capturedTime: "16:00" })).toBe(true);
    expect(sourceContentChanged(STORED, { ...draft, captureLat: "48.2" })).toBe(true);
    expect(
      sourceContentChanged(STORED, {
        ...draft,
        links: [{ ...draft.links[0], url: "https://t.me/c/2" }],
      }),
    ).toBe(true);
    expect(sourceContentChanged(STORED, { ...draft, tagIds: [] })).toBe(true);
    expect(sourceContentChanged(STORED, { ...draft, file: null })).toBe(true);
  });
});

describe("modifiedOwnedSourceIds", () => {
  it("collects edited kept and attached owned sources and skips untouched, foreign, superseded, and new drafts", () => {
    const keptOwned = source({ id: "s-kept", title: "Kept", owner: OWNER });
    const keptForeign = source({ id: "s-foreign", title: "Foreign", owner: BOB });
    const keptSuperseded = source({
      id: "s-old",
      title: "Old",
      head_id: "s-head",
      current_version_no: 2,
      owner: OWNER,
    });
    const attachedOwned = sourceListItem({ id: "s-attached", title: "Attached", owner: OWNER });
    const attachedUntouched = sourceListItem({
      id: "s-untouched",
      title: "Untouched",
      owner: OWNER,
    });
    const attachedForeign = sourceListItem({ id: "s-bob", title: "Bob", owner: BOB });

    const drafts: SourceDraft[] = [
      { ...sourceDraftFrom(keptOwned), title: "Kept edited" },
      { ...sourceDraftFrom(keptOwned), role: "indirect", isGraphic: true },
      { ...sourceDraftFrom(keptForeign), title: "Should ignore" },
      { ...sourceDraftFrom(keptSuperseded), title: "Should ignore" },
      { ...sourceDraftFromExisting(attachedOwned, "direct", OWNER.username), title: "Attached edited" },
      sourceDraftFromExisting(attachedUntouched, "direct", OWNER.username),
      sourceDraftFromExisting(attachedForeign, "indirect", OWNER.username),
      newSourceDraft(),
    ];

    expect(
      modifiedOwnedSourceIds(drafts, [keptOwned, keptForeign, keptSuperseded], OWNER.username),
    ).toEqual(["s-kept", "s-attached"]);
  });
});

describe("withSourcePublishEventIds", () => {
  it("attaches publish_event_ids to matching kept and attached sources when events are picked", () => {
    const kept = sourceCreatePayload(sourceDraftFrom(STORED));
    const attached = sourceCreatePayload(
      sourceDraftFromExisting(sourceListItem({ id: "s-attached" }), "direct", OWNER.username),
    );
    const fresh = sourceCreatePayload(linked("https://t.me/c/9"));

    expect(withSourcePublishEventIds([kept, attached, fresh], [], { ev1: ["s1"] })).toEqual([
      kept,
      attached,
      fresh,
    ]);

    const updated = withSourcePublishEventIds(
      [kept, attached, fresh],
      ["ev1", "ev2"],
      { ev1: ["s1", "s-attached"], ev2: ["s-attached"] },
    );
    expect(updated[0]).toEqual({ ...kept, publish_event_ids: ["ev1"] });
    expect(updated[1]).toEqual({ ...attached, publish_event_ids: ["ev1", "ev2"] });
    expect(updated[2]).toEqual(fresh);
  });
});

describe("cited source clips", () => {
  it("treats clips as a citation edit rather than a source content edit", () => {
    const clips = [{ start_s: 3.5, end_s: 8.0 }];
    const edited: SourceDraft = { ...sourceDraftFrom(STORED), clips };

    expect(sourceCreatePayload(edited).clips).toEqual(clips);
    expect(sourceContentChanged(STORED, edited)).toBe(false);
    expect(sourcesChanged([STORED], [edited])).toBe(true);
    expect(sourcesChanged([{ ...STORED, clips }], [edited])).toBe(false);
  });
});
