import { useEffect, useState } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { MissingFieldKey } from "@/lib/eventMeta";
import type { ProofImages, SourceDraft } from "@/lib/sources";

const upload = vi.hoisted(() => vi.fn());
const importFile = vi.hoisted(() => vi.fn());
const copyProof = vi.hoisted(() => vi.fn());
const listSourcesMock = vi.hoisted(() => vi.fn());
const getSourceMock = vi.hoisted(() => vi.fn());
const duplicateMock = vi.hoisted(() => vi.fn());
const probeMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  uploadSourceFile: upload,
  importSourceFile: importFile,
  stageProofImage: copyProof,
  listSources: listSourcesMock,
  getStandaloneSource: getSourceMock,
  duplicateSource: duplicateMock,
  probeStandaloneSource: probeMock,
}));

import { blankLink, newSourceDraft, sourceCreatePayload, sourceDraftFrom, type SourceMatch } from "@/lib/sources";
import { BOB, OWNER, source, standaloneSourceItem } from "@/test/eventDetail";
import { tinyGif } from "@/test/gif";
import { pickOption } from "@/test/options";
import { pastedSnapshotRefused, sourcesBlockWrite, SourcesField } from "./SourcesField";

/** The list as the host last rendered it. */
const seen: { current: SourceDraft[] } = { current: [] };

function Host({
  initial,
  invalidKeys = new Set(),
  attempt = 0,
  proofImages,
  currentUsername = null,
}: {
  initial: SourceDraft[];
  invalidKeys?: Set<MissingFieldKey>;
  attempt?: number;
  proofImages?: ProofImages;
  currentUsername?: string | null;
}) {
  const [sources, setSources] = useState(initial);
  const [tags, setTags] = useState([{ id: "t1", name: "armor" }]);
  useEffect(() => {
    seen.current = sources;
  }, [sources]);
  return (
    <SourcesField
      sources={sources}
      setSources={setSources}
      tags={tags}
      setTags={setTags}
      invalidKeys={invalidKeys}
      attempt={attempt}
      proofImages={proofImages}
      currentUsername={currentUsername}
    />
  );
}

const withUrl = (url: string): SourceDraft => {
  const draft = newSourceDraft();
  return { ...draft, links: [{ ...blankLink(), url }] };
};

// jsdom has no layout: each editor sits 100px after the previous one in the Sources row, and
// the row records where it was asked to scroll.
const scrolledTo = vi.fn();
const ITEM_LEFT = 100;

function inRow(el: HTMLElement): HTMLElement | null {
  const row = el.parentElement;
  return row?.getAttribute("aria-label") === "Sources" ? row : null;
}

describe("SourcesField", () => {
  beforeEach(() => {
    probeMock.mockResolvedValue({ matches: [] });
    vi.spyOn(HTMLElement.prototype, "offsetLeft", "get").mockImplementation(function (this: HTMLElement) {
      const row = inRow(this);
      return row ? Array.from(row.children).indexOf(this) * ITEM_LEFT : 0;
    });
    vi.spyOn(Element.prototype, "scrollTo").mockImplementation(function (
      this: Element,
      options?: ScrollToOptions | number,
    ) {
      if (this.getAttribute("aria-label") === "Sources") scrolledTo((options as ScrollToOptions).left);
    });
  });
  afterEach(() => vi.restoreAllMocks());

  it("starts with the editors it is given and adds one per click, showing it", () => {
    render(<Host initial={[newSourceDraft()]} />);
    expect(screen.getAllByRole("region", { name: /^Source \d$/ })).toHaveLength(1);
    // One source: the form needs a source, and there is nothing to move between.
    expect(screen.queryByRole("button", { name: /^Remove source \d$/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Next source" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Add a source" }));
    expect(screen.getAllByRole("region", { name: /^Source \d$/ })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Remove source 2" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next source" })).toBeInTheDocument();
    expect(scrolledTo).toHaveBeenLastCalledWith(ITEM_LEFT);
  });

  it("keeps every editor mounted in a row named Sources", () => {
    render(<Host initial={[withUrl("https://a.example/1"), withUrl("https://b.example/2")]} />);
    const row = screen.getByRole("region", { name: "Sources" });
    expect(within(row).getAllByRole("region", { name: /^Source \d$/ })).toHaveLength(2);
    expect(screen.getByRole("textbox", { name: "Source 1 link 1" })).toHaveValue("https://a.example/1");
    expect(screen.getByRole("textbox", { name: "Source 2 link 1" })).toHaveValue("https://b.example/2");
  });

  it("removes an editor on a confirming second click and shows its neighbour", () => {
    render(
      <Host
        initial={[
          withUrl("https://a.example/1"),
          withUrl("https://b.example/2"),
          withUrl("https://c.example/3"),
        ]}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove source 3" }));
    expect(seen.current).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove source 3" }));
    expect(seen.current.map((d) => d.links[0].url)).toEqual([
      "https://a.example/1",
      "https://b.example/2",
    ]);
    expect(scrolledTo).toHaveBeenLastCalledWith(ITEM_LEFT);

    fireEvent.click(screen.getByRole("button", { name: "Remove source 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove source 1" }));
    expect(seen.current.map((d) => d.links[0].url)).toEqual(["https://b.example/2"]);
  });

  it("moves a source earlier or later, shows it and keeps the focus on the control", () => {
    render(
      <Host
        initial={[
          withUrl("https://a.example/1"),
          withUrl("https://b.example/2"),
          withUrl("https://c.example/3"),
        ]}
      />
    );
    const urls = () => seen.current.map((d) => d.links[0].url);
    expect(screen.getByRole("button", { name: "Move source 1 earlier" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Move source 3 later" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Move source 1 later" }));
    expect(urls()).toEqual(["https://b.example/2", "https://a.example/1", "https://c.example/3"]);
    expect(screen.getByRole("textbox", { name: "Source 2 link 1" })).toHaveValue("https://a.example/1");
    expect(scrolledTo).toHaveBeenLastCalledWith(ITEM_LEFT);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move source 2 later" }));

    // At the end of the row the control turns disabled and its pair takes the focus.
    fireEvent.click(screen.getByRole("button", { name: "Move source 2 later" }));
    expect(urls()).toEqual(["https://b.example/2", "https://c.example/3", "https://a.example/1"]);
    expect(screen.getByRole("button", { name: "Move source 3 later" })).toBeDisabled();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move source 3 earlier" }));

    fireEvent.click(screen.getByRole("button", { name: "Move source 3 earlier" }));
    expect(urls()).toEqual(["https://b.example/2", "https://a.example/1", "https://c.example/3"]);
  });

  it("offers no move with a lone source", () => {
    render(<Host initial={[newSourceDraft()]} />);
    expect(screen.queryByRole("button", { name: /^Move source/ })).toBeNull();
  });

  it("shows the first source with a gap on a publish attempt", () => {
    const complete = withUrl("https://a.example/1");
    const bare = newSourceDraft();
    const { rerender } = render(<Host initial={[complete, bare]} />);
    expect(scrolledTo).not.toHaveBeenCalled();
    rerender(
      <Host
        initial={[complete, bare]}
        invalidKeys={new Set(["source_link"])}
        attempt={1}
      />
    );
    expect(scrolledTo).toHaveBeenLastCalledWith(ITEM_LEFT);
  });

  it("stops adding at the source cap and says what the cap is", () => {
    render(<Host initial={Array.from({ length: 10 }, () => newSourceDraft())} />);
    expect(screen.getByRole("button", { name: "Add a source" })).toBeDisabled();
    expect(screen.getByText("10 maximum.")).toBeInTheDocument();
  });

  const stagedFile = (id: string) => ({
    id,
    kind: "image",
    purpose: "source",
    sha256: "0",
    original_filename: `${id}.png`,
    storage_url: `https://cdn/uploads/${id}.png`,
    expires_at: "2099-01-01T00:00:00Z",
  });
  const pick = (name: string, type: string) =>
    fireEvent.change(document.querySelector('input[type="file"]')!, {
      target: { files: [new File(["a"], name, { type })] },
    });

  it("uploads a picked file at once and keeps the staged copy", async () => {
    upload.mockResolvedValue([stagedFile("u1")]);
    render(<Host initial={[newSourceDraft()]} />);
    const file = new File(["a"], "a.png", { type: "image/png" });
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } });

    expect(upload).toHaveBeenCalledWith(file);
    expect(seen.current[0].file?.state).toBe("uploading");
    expect(sourcesBlockWrite(seen.current)).toBe("Wait for the source files to finish uploading.");
    await waitFor(() => expect(seen.current[0].file?.state).toBe("staged"));
    expect(sourcesBlockWrite(seen.current)).toBeNull();
  });

  it("opens a source after the picking one for each further frame of a GIF", async () => {
    upload.mockResolvedValue([stagedFile("f1"), stagedFile("f2"), stagedFile("f3")]);
    const picked = {
      ...newSourceDraft(),
      role: "indirect" as const,
      captureDevice: "satellite" as const,
    };
    const after = withUrl("https://a.example/after");
    render(<Host initial={[picked, after]} />);
    pick("compare.gif", "image/gif");

    await waitFor(() => expect(seen.current).toHaveLength(4));
    expect(seen.current.map((d) => (d.file?.state === "staged" ? d.file.upload.id : null))).toEqual(
      ["f1", "f2", "f3", null]
    );
    expect(seen.current.slice(1, 3).map((d) => [d.role, d.captureDevice])).toEqual([
      ["indirect", "satellite"],
      ["indirect", "satellite"],
    ]);
    expect(seen.current[3].links[0].url).toBe("https://a.example/after");
  });

  describe("a GIF the server splits", () => {
    const pickGif = (frames: number) =>
      fireEvent.change(document.querySelector('input[type="file"]')!, {
        target: { files: [new File([tinyGif(frames)], "villaggio.gif", { type: "image/gif" })] },
      });

    it("names the split in the slot while it runs, then says what it became", async () => {
      let answer: (uploads: unknown[]) => void = () => {};
      upload.mockReturnValue(new Promise((done) => (answer = done)));
      render(<Host initial={[newSourceDraft()]} />);
      pickGif(3);

      const source = () => screen.getAllByRole("region", { name: /^Source \d$/ })[0];
      await waitFor(() =>
        expect(within(source()).getByRole("status")).toHaveTextContent(
          "Splitting villaggio.gif into 3 frames…"
        )
      );

      await act(async () => answer([stagedFile("f1"), stagedFile("f2"), stagedFile("f3")]));
      expect(seen.current).toHaveLength(3);
      expect(within(source()).getByRole("status")).toHaveTextContent("villaggio.gif became 3 images.");
      expect(screen.queryByText(/^Splitting/)).toBeNull();
    });

    it("uploads a GIF past the frame cap as before and prints the server's refusal", async () => {
      let refuse: (err: Error) => void = () => {};
      upload.mockReturnValue(new Promise((_, fail) => (refuse = fail)));
      render(<Host initial={[newSourceDraft()]} />);
      pickGif(7);

      await act(() => new Promise((done) => setTimeout(done)));
      expect(screen.getByRole("status")).toHaveTextContent("Uploading villaggio.gif…");
      expect(screen.queryByText(/^Splitting/)).toBeNull();

      await act(async () => refuse(new Error("This GIF holds 7 frames.")));
      expect(screen.getByRole("alert")).toHaveTextContent("villaggio.gif: This GIF holds 7 frames.");
      expect(screen.queryByText(/became/)).toBeNull();
    });
  });

  it("fails the pick when the frames of a GIF pass the source cap", async () => {
    upload.mockResolvedValue([stagedFile("f1"), stagedFile("f2"), stagedFile("f3")]);
    render(<Host initial={Array.from({ length: 9 }, () => newSourceDraft())} />);
    pick("compare.gif", "image/gif");

    await waitFor(() => expect(seen.current[0].file?.state).toBe("failed"));
    expect(seen.current).toHaveLength(9);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "compare.gif: This GIF holds 3 frames, one file each, and the form has room for 2."
    );
  });

  it("imports a link's file, then re-imports the file picked from the post", async () => {
    const staged = (id: string) => ({
      id,
      kind: "image",
      purpose: "source",
      sha256: "0",
      original_filename: null,
      storage_url: `https://cdn/uploads/${id}`,
      expires_at: "2099-01-01T00:00:00Z",
      post_media: ["image", "video"],
    });
    importFile.mockResolvedValueOnce(staged("u1")).mockResolvedValueOnce(staged("u2"));
    const url = "https://x.com/someone/status/1";
    render(<Host initial={[withUrl(url)]} />);
    fireEvent.click(screen.getByRole("button", { name: /^Import the file of source 1/ }));

    expect(importFile).toHaveBeenCalledWith(url, 0);
    expect(seen.current[0].file?.state).toBe("importing");
    expect(sourcesBlockWrite(seen.current)).toBe("Wait for the source files to finish uploading.");
    await waitFor(() => expect(seen.current[0].file?.state).toBe("staged"));

    fireEvent.change(screen.getByRole("combobox", { name: "Source 1 file from the post" }), {
      target: { value: "1" },
    });
    expect(importFile).toHaveBeenLastCalledWith(url, 1);
    await waitFor(() => {
      const file = seen.current[0].file;
      expect(file?.state === "staged" && file.upload.id).toBe("u2");
    });
  });

  it("prints an import refusal under the file slot", async () => {
    importFile.mockRejectedValue(new Error("The post serves no file."));
    render(<Host initial={[withUrl("https://t.me/channel/12345")]} />);
    fireEvent.click(screen.getByRole("button", { name: /^Import the file of source 1/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("t.me: The post serves no file.");
  });

  const PROOF = { eventId: "e1", urls: ["https://cdn/proof/a.jpg", "https://cdn/proof/b.jpg"] };
  const useProof = (n: number) =>
    screen.queryByRole("button", { name: `Use a proof image as the file of source ${n}` });

  it("copies a proof image into an empty source, then copies the one picked", async () => {
    const staged = (id: string) => ({
      id,
      kind: "image",
      purpose: "source",
      sha256: "0",
      original_filename: "footage.jpg",
      storage_url: `https://cdn/uploads/${id}.jpg`,
      expires_at: "2099-01-01T00:00:00Z",
    });
    copyProof.mockResolvedValueOnce(staged("u1")).mockResolvedValueOnce(staged("u2"));
    render(<Host initial={[withUrl("https://example.com/a")]} proofImages={PROOF} />);
    fireEvent.click(useProof(1)!);

    expect(copyProof).toHaveBeenCalledWith("e1", PROOF.urls[0]);
    expect(seen.current[0].file?.state).toBe("copying");
    expect(screen.getByRole("status")).toHaveTextContent("Copying proof image 1 of 2…");
    expect(sourcesBlockWrite(seen.current)).toBe("Wait for the source files to finish uploading.");
    await waitFor(() => expect(seen.current[0].file?.state).toBe("staged"));
    expect(useProof(1)).toBeNull();

    fireEvent.change(screen.getByRole("combobox", { name: "Source 1 proof image" }), {
      target: { value: "1" },
    });
    expect(copyProof).toHaveBeenLastCalledWith("e1", PROOF.urls[1]);
    await waitFor(() => {
      const file = seen.current[0].file;
      expect(file?.state === "staged" && file.upload.id).toBe("u2");
    });
  });

  it("offers a proof image only while no direct or indirect source holds a file", () => {
    const filed: SourceDraft = {
      ...withUrl("https://example.com/a"),
      file: {
        state: "stored",
        media: { id: "m1", role: "source", kind: "image", sha256: "0", storage_url: "https://cdn/m1.jpg" },
      },
    };
    const context: SourceDraft = { ...withUrl("https://example.com/c"), role: "context" };
    const { unmount } = render(
      <Host initial={[filed, withUrl("https://example.com/b")]} proofImages={PROOF} />
    );
    expect(useProof(2)).toBeNull();
    unmount();

    render(<Host initial={[context, withUrl("https://example.com/b")]} proofImages={PROOF} />);
    expect(useProof(1)).toBeNull();
    expect(useProof(2)).not.toBeNull();
  });

  it("prints a proof image refusal under the file slot", async () => {
    copyProof.mockRejectedValue(new Error("This image is not a stored proof image."));
    render(<Host initial={[withUrl("https://example.com/a")]} proofImages={PROOF} />);
    fireEvent.click(useProof(1)!);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Proof image: This image is not a stored proof image."
    );
  });

  it("flags the section when no direct or indirect source carries a file", () => {
    render(<Host initial={[newSourceDraft()]} invalidKeys={new Set(["source_file"])} />);
    expect(screen.getByText("Add a file to a direct or indirect source.")).toBeInTheDocument();
  });

  it("flags the section when a file has no direct or indirect role", () => {
    render(<Host initial={[newSourceDraft()]} invalidKeys={new Set(["source_role"])} />);
    expect(screen.getByText("Set a source role to direct or indirect.")).toBeInTheDocument();
  });

  it("replaces a single blank placeholder when attaching an own source and shows another analyst's read-only", async () => {
    const own = standaloneSourceItem({ id: "s-own", title: "My clip", owner: OWNER });
    const other = standaloneSourceItem({ id: "s-bob", title: "Bob clip", owner: BOB });
    listSourcesMock.mockResolvedValue({ items: [own, other], total: 2 });

    render(<Host initial={[newSourceDraft()]} currentUsername={OWNER.username} />);

    fireEvent.click(screen.getByRole("button", { name: "Attach existing" }));
    fireEvent.click(await screen.findByRole("option", { name: /My clip/ }));

    expect(seen.current).toHaveLength(1);
    expect(seen.current[0].sourceId).toBe("s-own");
    expect(screen.getByRole("textbox", { name: "Source 1 title" })).toHaveValue("My clip");

    fireEvent.click(screen.getByRole("button", { name: "Attach existing" }));
    fireEvent.click(await screen.findByRole("option", { name: /Bob clip/ }));

    expect(seen.current).toHaveLength(2);
    expect(seen.current[1].sourceId).toBe("s-bob");
    expect(screen.getByText("Owned by bob (read-only)")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Source 2 title" })).toBeNull();
  });
});

describe("pastedSnapshotRefused", () => {
  it("refuses a paste off the archive hosts and lets a blank one pass", () => {
    const draft = withUrl("https://t.me/c/1");
    expect(pastedSnapshotRefused([draft])).toBe(false);
    const pasted = (snapshotUrl: string) => [
      { ...draft, links: [{ ...draft.links[0], snapshotUrl }] },
    ];
    expect(pastedSnapshotRefused(pasted("https://evil.example/x"))).toBe(true);
    expect(pastedSnapshotRefused(pasted("https://archive.ph/abcde"))).toBe(false);
  });
});

describe("SourcesField with a source pinned to an earlier version", () => {
  const pinned = source({
    id: "v1",
    title: "Clip",
    role: "indirect",
    head_id: "head",
    version_no: 1,
    current_version_no: 2,
  });

  it("shows the earlier version read-only and swaps it for the current version in place", async () => {
    getSourceMock.mockResolvedValue({
      ...standaloneSourceItem({ id: "head", title: "Clip, corrected", owner: OWNER }),
      can_edit: true,
      can_delete: false,
      cited_events: [],
      cited_cases: [],
      versions: [],
      next_version_no: 2,
      citing_events: [],
    });
    const first = withUrl("https://t.me/channel/1");
    render(<Host initial={[first, sourceDraftFrom(pinned)]} currentUsername={OWNER.username} />);

    const block = screen.getByRole("region", { name: "Source 2" });
    const current = within(block).getByRole("link", { name: "View current version" });
    expect(current.parentElement).toHaveTextContent("Version 1 (read-only) · View current version");
    expect(current).toHaveAttribute("href", "/sources/head");
    expect(current).toHaveAttribute("target", "_blank");
    expect(screen.queryByRole("textbox", { name: "Source 2 title" })).toBeNull();

    const useCurrent = within(block).getByRole("button", { name: "Use v2" });
    expect(useCurrent.className.split(" ")).not.toContain("border");
    fireEvent.click(useCurrent);

    await waitFor(() => expect(seen.current[1].sourceId).toBe("head"));
    expect(getSourceMock).toHaveBeenCalledWith("head");
    expect(seen.current[1]).toMatchObject({ id: null, role: "indirect", title: "Clip, corrected" });
    expect(seen.current[1].stored?.head_id).toBeNull();
    expect(screen.getByRole("textbox", { name: "Source 2 title" })).toHaveValue("Clip, corrected");
    expect(screen.queryByText(/Version 1 \(read-only\)/)).toBeNull();
  });
});

describe("SourcesField with another analyst's source", () => {
  const cited = source({
    id: "s-bob",
    title: "Bob clip",
    role: "direct",
    owner: BOB,
    capture_device: "drone",
  });
  const detail = (overrides = {}) => ({
    ...standaloneSourceItem({ id: "dup", title: "Bob clip", owner: OWNER, capture_device: "drone" }),
    duplicated_from_source_id: "s-bob",
    can_edit: true,
    can_delete: true,
    cited_events: [],
    cited_cases: [],
    versions: [],
    next_version_no: 2,
    citing_events: [],
    ...overrides,
  });

  it("shows it read-only inside the locked card header, names its owner, and keeps its role the form's to set", () => {
    render(<Host initial={[sourceDraftFrom(cited)]} currentUsername={OWNER.username} />);

    const block = screen.getByRole("region", { name: "Source 1" });
    expect(within(block).getByText("Owned by bob (read-only)")).toBeInTheDocument();
    const duplicateBtn = within(block).getByRole("button", { name: "Duplicate to my sources" });
    expect(duplicateBtn).toHaveTextContent("");
    expect(duplicateBtn.className.split(" ")).not.toContain("border");
    expect(duplicateBtn.className.split(" ")).toContain("sm:size-8");
    expect(screen.queryByRole("textbox", { name: "Source 1 title" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Source 1 capture device" })).toBeNull();
    expect(within(block).getByRole("heading", { name: "Bob clip" })).toBeInTheDocument();

    pickOption(screen.getByRole("combobox", { name: "Source 1 role" }), "Indirect");
    expect(seen.current[0]).toMatchObject({ id: "s-bob", role: "indirect", title: "Bob clip" });
  });

  it("swaps the citation for the analyst's duplicate, which the analyst edits", async () => {
    duplicateMock.mockResolvedValue(detail());
    render(<Host initial={[sourceDraftFrom({ ...cited, role: "indirect" })]} currentUsername={OWNER.username} />);

    fireEvent.click(screen.getByRole("button", { name: "Duplicate to my sources" }));

    await waitFor(() => expect(seen.current[0].sourceId).toBe("dup"));
    expect(duplicateMock).toHaveBeenCalledWith("s-bob");
    expect(seen.current[0]).toMatchObject({ id: null, role: "indirect", duplicatedFromSourceId: "s-bob" });
    expect(screen.getByRole("textbox", { name: "Source 1 title" })).toHaveValue("Bob clip");
    expect(screen.getByText("Duplicate of bob's source, media reused")).toBeInTheDocument();
    expect(screen.queryByText("Owned by bob (read-only)")).toBeNull();
  });

  it("puts an earlier version of another analyst's source in the card header, and duplicates it as it reads", async () => {
    duplicateMock.mockResolvedValue(detail());
    const pinned = { ...cited, id: "s-bob-v1", head_id: "s-bob", current_version_no: 2 };
    render(<Host initial={[sourceDraftFrom(pinned)]} currentUsername={OWNER.username} />);

    const block = screen.getByRole("region", { name: "Source 1" });
    const current = within(block).getByRole("link", { name: "View current version" });
    expect(current.parentElement).toHaveTextContent(
      "Version 1 · Owned by bob · View current version",
    );
    expect(within(block).getByRole("button", { name: "Use v2" })).toBeInTheDocument();
    expect(screen.queryByText("Owned by bob (read-only)")).toBeNull();
    fireEvent.click(within(block).getByRole("button", { name: "Duplicate to my sources" }));

    await waitFor(() => expect(seen.current[0].sourceId).toBe("dup"));
    expect(duplicateMock).toHaveBeenCalledWith("s-bob-v1");
  });

  it("prints a refused duplicate inside the card header", async () => {
    duplicateMock.mockRejectedValue(new Error("Network down"));
    render(<Host initial={[sourceDraftFrom(cited)]} currentUsername={OWNER.username} />);

    const block = screen.getByRole("region", { name: "Source 1" });
    fireEvent.click(within(block).getByRole("button", { name: "Duplicate to my sources" }));

    expect(await within(block).findByRole("alert")).toHaveTextContent("Network down");
    expect(seen.current[0].id).toBe("s-bob");
  });
});

describe("SourcesField live probe and one-click Cite this source", () => {
  const SHA = "a".repeat(64);
  const makeMatch = (overrides: Partial<SourceMatch> = {}): SourceMatch => ({
    id: "m-bob",
    title: "Bob verified clip",
    owner: BOB,
    links: [
      {
        url: "https://t.me/channel/77",
        posted_at: null,
        posted_at_precision: "instant",
        archived: null,
      },
    ],
    capture_device: "drone",
    is_graphic: false,
    media: null,
    is_draft: false,
    created_at: "2026-05-01T00:00:00Z",
    match_reason: "Same media file (SHA-256)",
    event_citation_count: 2,
    case_citation_count: 0,
    ...overrides,
  });

  const detailFor = (match: SourceMatch) => ({
    ...standaloneSourceItem({
      id: match.id,
      title: match.title,
      owner: match.owner,
      links: match.links,
      capture_device: match.capture_device ?? null,
    }),
    can_edit: match.owner.username === OWNER.username,
    can_delete: false,
    cited_events: [],
    cited_cases: [],
    versions: [],
    next_version_no: 2,
    citing_events: [],
  });

  beforeEach(() => {
    probeMock.mockReset();
    getSourceMock.mockReset();
  });

  it("groups matches as Your sources and Other analysts and swaps a local v0 draft on Cite this source", async () => {
    const ownMatch = makeMatch({
      id: "m-own",
      title: "My curated clip",
      owner: OWNER,
      match_reason: "Same source URL",
    });
    const bobMatch = makeMatch({
      id: "m-bob",
      title: "Bob verified clip",
      owner: BOB,
      match_reason: "Same media file (SHA-256)",
    });
    probeMock.mockResolvedValue({ matches: [ownMatch, bobMatch] });
    getSourceMock.mockResolvedValue(detailFor(bobMatch));

    const v0Draft = source({
      id: "s-v0",
      title: "",
      role: "indirect",
      version_no: 0,
      is_draft: true,
      owner: OWNER,
      links: [
        {
          url: "https://t.me/channel/77",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
      ],
      media: {
        id: "med-v0",
        role: "source",
        kind: "image",
        sha256: SHA,
        storage_url: "https://cdn/v0.jpg",
      },
    });
    const secondSlot = withUrl("https://example.com/other");

    render(
      <Host
        initial={[sourceDraftFrom(v0Draft), secondSlot]}
        currentUsername={OWNER.username}
      />,
    );

    const card = screen.getByRole("region", { name: "Source 1" });
    expect(await within(card).findByText("2 matching sources on Vidit")).toBeInTheDocument();
    expect(probeMock).toHaveBeenCalledWith(
      {
        urls: ["https://t.me/channel/77"],
        upload_id: null,
        sha256: SHA,
        exclude_source_id: "s-v0",
      },
      expect.any(AbortSignal),
    );
    expect(within(card).getByText("Your sources")).toBeInTheDocument();
    expect(within(card).getByText("Other analysts")).toBeInTheDocument();
    expect(within(card).getByText(/bob/)).toBeInTheDocument();

    const citeButtons = within(card).getAllByRole("button", { name: "Cite this source" });
    fireEvent.click(citeButtons[1]);

    await waitFor(() => expect(seen.current[0].sourceId).toBe("m-bob"));
    expect(getSourceMock).toHaveBeenCalledWith("m-bob");
    expect(seen.current[0]).toMatchObject({
      id: null,
      sourceId: "m-bob",
      role: "indirect",
      replacesDraftSourceId: "s-v0",
    });
    expect(seen.current[1].links[0].url).toBe("https://example.com/other");
    expect(sourceCreatePayload(seen.current[0])).toMatchObject({
      id: null,
      source_id: "m-bob",
      replaces_draft_source_id: "s-v0",
      role: "indirect",
    });
    expect(screen.getByText("Owned by bob (read-only)")).toBeInTheDocument();
  });

  it("does not mark a v1 source for draft cleanup when replaced via Cite this source", async () => {
    const bobMatch = makeMatch({ id: "m-bob", owner: BOB });
    probeMock.mockResolvedValue({ matches: [bobMatch] });
    getSourceMock.mockResolvedValue(detailFor(bobMatch));

    const v1Source = source({
      id: "s-v1",
      title: "My v1 clip",
      role: "direct",
      version_no: 1,
      is_draft: false,
      owner: OWNER,
    });

    render(<Host initial={[sourceDraftFrom(v1Source)]} currentUsername={OWNER.username} />);

    const card = screen.getByRole("region", { name: "Source 1" });
    fireEvent.click(await within(card).findByRole("button", { name: "Cite this source" }));

    await waitFor(() => expect(seen.current[0].sourceId).toBe("m-bob"));
    expect(seen.current[0].replacesDraftSourceId).toBeUndefined();
    expect(sourceCreatePayload(seen.current[0])).not.toHaveProperty("replaces_draft_source_id");
  });

  it("filters out sources already attached to another slot of the event and prints fetch errors", async () => {
    const attached = makeMatch({ id: "s-already", title: "Already here", owner: BOB });
    const fresh = makeMatch({ id: "m-fresh", title: "Fresh match", owner: BOB });
    probeMock.mockResolvedValue({ matches: [attached, fresh] });
    getSourceMock.mockRejectedValue(new Error("Could not load source"));

    const existingSlot = sourceDraftFrom(source({ id: "s-already", title: "Already here", owner: BOB }));
    const editableSlot = withUrl("https://t.me/channel/77");

    render(<Host initial={[editableSlot, existingSlot]} currentUsername={OWNER.username} />);

    const card = screen.getByRole("region", { name: "Source 1" });
    expect(await within(card).findByText("1 matching source from another analyst")).toBeInTheDocument();
    expect(within(card).queryByText("Already here")).toBeNull();
    expect(within(card).getByText("Fresh match")).toBeInTheDocument();

    fireEvent.click(within(card).getByRole("button", { name: "Cite this source" }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("Could not load source");
    expect(seen.current[0].sourceId).toBeUndefined();
  });
});
