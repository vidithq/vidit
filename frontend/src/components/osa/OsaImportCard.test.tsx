import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { strToU8, zipSync } from "fflate";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const routerPush = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: routerPush }),
}));

const refreshDetections = vi.fn();
vi.mock("@/contexts/DraftsContext", () => ({
  useDraftsCount: () => ({ count: 0, refresh: refreshDetections }),
}));

const conflicts = [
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
const tags = [{ id: "t1", name: "Bridge" }];

vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => ({
    data:
      path === "/conflicts"
        ? conflicts
        : path === "/conflicts/suggested"
          ? [conflicts[0]]
          : path === "/tags"
            ? tags
            : null,
    error: null,
    loading: false,
    refetch: vi.fn(),
  }),
}));

const importOsaFile = vi.fn();
vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  importOsaFile: (file: File, options?: { conflictId?: string }) => importOsaFile(file, options),
}));

const uploadSourceFile = vi.fn();
const uploadProofImage = vi.fn();
vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  uploadSourceFile: (file: File) => uploadSourceFile(file),
  uploadProofImage: (file: File) => uploadProofImage(file),
}));

import { plainError } from "@/lib/errors";
import { OsaImportError } from "@/lib/osa";
import { consumeSubmitHandoff } from "@/lib/osaHandoff";
import { OsaImportCard } from "./OsaImportCard";

function makeJsonFile(doc: unknown, name = "sample.osa.json"): File {
  return new File([JSON.stringify(doc)], name, { type: "application/json" });
}

function makeZipFile(entries: Record<string, Uint8Array>, name = "sample.osa.zip"): File {
  const bytes = zipSync(entries);
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return new File([copy], name, { type: "application/zip" });
}

function pickFile(container: HTMLElement, file: File) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
  fireEvent.change(input, { target: { files: [file] } });
}

beforeEach(() => {
  routerPush.mockReset();
  importOsaFile.mockReset();
  refreshDetections.mockReset();
  uploadSourceFile.mockReset();
  uploadProofImage.mockReset();
  window.sessionStorage.clear();
  consumeSubmitHandoff();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("OsaImportCard", () => {
  it("renders a clean dropzone only at rest and rejects unsupported extensions", () => {
    const shell = vi.fn(({ actions, body }) => (
      <div>
        <div data-testid="shell-actions">{actions}</div>
        {body}
      </div>
    ));
    const { container } = render(<OsaImportCard username="ana" shell={shell} />);

    expect(screen.getByRole("heading", { name: "Import an OSA file" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /Conflict/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Import/i })).toBeNull();
    expect(shell).toHaveBeenLastCalledWith(expect.objectContaining({ actions: null }));

    pickFile(container, new File(["hello"], "notes.txt", { type: "text/plain" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Pick an OSA JSON (.osa.json) or package (.osa.zip) file.",
    );
  });

  it("refuses an oversized package before reading it", () => {
    const { container } = render(<OsaImportCard username="ana" />);
    const big = new File(["x"], "case.osa.zip", { type: "application/zip" });
    Object.defineProperty(big, "size", { value: 101 * 1024 * 1024 });
    pickFile(container, big);
    expect(screen.getByRole("alert")).toHaveTextContent("over the 100 MiB import limit");
  });

  it("stages a single-event .osa.zip into a submit handoff and redirects to /submit?mode=single", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:preview");
    const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    uploadSourceFile.mockResolvedValueOnce([
      {
        id: "up-1",
        kind: "image",
        purpose: "source",
        sha256: "1111",
        original_sha256: null,
        mime: "image/jpeg",
        original_filename: "clip.jpg",
        storage_url: "https://cdn.test/src/up-1.jpg",
        expires_at: "2099-01-01T00:00:00Z",
      },
    ]);
    uploadProofImage.mockResolvedValueOnce([
      {
        id: "up-2",
        kind: "image",
        purpose: "proof",
        sha256: "2222",
        original_sha256: null,
        mime: "image/png",
        original_filename: "proof.png",
        storage_url: "https://cdn.test/proof/up-2.png",
        expires_at: "2099-01-01T00:00:00Z",
      },
    ]);

    const doc = {
      events: [
        {
          id: "ev-1",
          title: "Bridge strike",
          location: { lat: 48.5, lng: 35.1 },
          topics: ["Q110999040"],
          tags: ["Bridge"],
          sources: [{ id: "s1", role: "direct" }],
          proof: {
            text: "Matched pier.",
            media: [{ sha256: "2222", mime: "image/png", filename: "proof.png" }],
          },
        },
      ],
      sources: [
        {
          id: "s1",
          title: "Clip",
          links: [{ url: "https://example.com/1" }],
          media: { sha256: "1111", mime: "image/jpeg", filename: "clip.jpg" },
        },
      ],
    };
    const zip = makeZipFile(
      {
        "document.osa.json": strToU8(JSON.stringify(doc)),
        "files/1111.jpg": new Uint8Array([1, 2]),
        "files/2222.png": new Uint8Array([3, 4]),
      },
      "bridge.osa.zip",
    );

    const { container } = render(<OsaImportCard username="ana" />);
    pickFile(container, zip);

    await waitFor(() => expect(routerPush).toHaveBeenCalledWith("/submit?mode=single"));
    expect(revokeSpy).toHaveBeenCalled();

    const handoff = consumeSubmitHandoff();
    expect(handoff?.label).toBe("Loaded from bridge.osa.zip");
    expect(handoff?.draft.title).toBe("Bridge strike");
    expect(handoff?.draft.conflictIds).toEqual(["c1"]);
    expect(handoff?.draft.tagIds).toEqual(["t1"]);
    expect(handoff?.draft.proof).toContain("https://cdn.test/proof/up-2.png");
  });

  it("shows one preview per event, using the proof clip when the first source is a link", async () => {
    vi.spyOn(URL, "createObjectURL").mockImplementation((blob) =>
      blob instanceof Blob && blob.type === "video/mp4" ? "blob:proof" : "blob:photo",
    );
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const sources = [
      { id: "link", links: [{ url: "https://example.org/post" }] },
      { id: "photo", media: { sha256: "aaaa", mime: "image/jpeg" } },
    ];
    const proof = { media: [{ sha256: "bbbb", mime: "video/mp4" }] };
    const events = [
      { id: "ev-1", title: "Link first", sources: [{ id: "link" }, { id: "photo" }], proof },
      { id: "ev-2", title: "Photo first", sources: [{ id: "photo" }], proof },
    ];
    const zip = makeZipFile({
      "document.osa.json": strToU8(JSON.stringify({ events, sources })),
      "files/aaaa.jpg": new Uint8Array([1, 2]),
      "files/bbbb.mp4": new Uint8Array([3, 4]),
    });
    const { container } = render(<OsaImportCard username="ana" />);
    pickFile(container, zip);
    await screen.findByText("Link first");
    expect(container.querySelectorAll("video")).toHaveLength(1);
    expect(container.querySelector("video")).toHaveAttribute("src", "blob:proof#t=0.1");
    expect(container.querySelectorAll("img")).toHaveLength(1);
    expect(container.querySelector("img")).toHaveAttribute("src", "blob:photo");
  });

  it("previews a case package in wide 65:35 layout, recalculates default conflict, and redirects to the case", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:img");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    const doc = {
      cases: [
        {
          id: "case-1",
          title: "Northern dossier",
          description: "Sector overview.",
          events: [{ id: "ev-1" }, { id: "ev-2" }],
          sources: [{ id: "src-case" }],
        },
      ],
      events: [
        {
          id: "ev-1",
          title: "Complete once conflict set",
          location: { lat: 48.5, lng: 35.1 },
          time: [{ value: "2026-05-01" }],
          sources: [{ id: "src-ev", role: "direct" }],
          proof: {
            text: "Matched.",
            media: [{ sha256: "aaaa", mime: "image/png", filename: "proof.png" }],
          },
        },
        {
          id: "ev-2",
          title: "No proof event",
          location: { lat: 48.6, lng: 35.2 },
          time: [{ value: "2026-05-02" }],
          topics: ["Q110999040"],
          sources: [{ id: "src-ev", role: "direct" }],
        },
      ],
      sources: [
        {
          id: "src-ev",
          title: "Event footage",
          links: [{ url: "https://t.me/channel/1" }],
          media: { sha256: "bbbb", mime: "image/jpeg", filename: "ev.jpg" },
        },
        {
          id: "src-case",
          title: "Collected satellite lead",
          capture_device: "satellite",
          links: [{ url: "https://example.com/sat" }],
        },
      ],
    };
    const zip = makeZipFile(
      {
        "document.osa.json": strToU8(JSON.stringify(doc)),
        "files/aaaa.png": new Uint8Array([1, 2]),
        "files/bbbb.jpg": new Uint8Array([3, 4]),
      },
      "dossier.osa.zip",
    );

    importOsaFile.mockResolvedValueOnce({
      events: { created: 2, updated: 0, skipped: 0 },
      cases: { created: 1, updated: 0, skipped: 0 },
      sources: { created: 2, reused: 0 },
      warnings: [],
      created_event_ids: ["e1"],
      draft_event_ids: ["e2"],
      created_case_ids: ["case-row-1"],
      created_source_ids: [],
    });

    const shell = vi.fn(({ actions, body }) => (
      <div>
        <div data-testid="shell-actions">{actions}</div>
        {body}
      </div>
    ));
    const { container } = render(<OsaImportCard username="ana" shell={shell} />);
    pickFile(container, zip);

    expect(await screen.findByRole("heading", { name: "Northern dossier" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Description" })).toBeInTheDocument();
    expect(screen.getByText("Sector overview.")).toBeInTheDocument();
    expect(shell).toHaveBeenLastCalledWith(expect.objectContaining({ column: "wide" }));
    expect(screen.getByRole("heading", { name: "Sources (1)" })).toBeInTheDocument();
    expect(screen.getByText("Collected satellite lead")).toBeInTheDocument();
    expect(screen.queryByText("Event footage")).toBeNull();
    expect(screen.queryByText(/No proof$/i)).toBeNull();

    // Initially ev-1 misses conflict and ev-2 misses proof image -> 0 geolocated, 2 drafts.
    const summary = screen.getByRole("region", { name: "Import summary" });
    expect(within(summary).getByText("File")).toBeInTheDocument();
    expect(within(summary).getByText("dossier.osa.zip")).toBeInTheDocument();
    expect(within(summary).getByText("0 events")).toBeInTheDocument();
    expect(within(summary).getByText("2 events")).toBeInTheDocument();

    // Selecting a default conflict promotes ev-1 immediately to Geolocated (1 geolocated, 1 draft).
    fireEvent.click(screen.getByRole("button", { name: /Add Russo-Ukrainian war/ }));
    expect(within(summary).getAllByText("1 event")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(importOsaFile).toHaveBeenCalledWith(zip, { conflictId: "c1" }));
    expect(refreshDetections).toHaveBeenCalledTimes(1);
    expect(routerPush).toHaveBeenCalledWith("/cases/case-row-1");
  });

  it("blocks Import and names the cause when an event has no location, and renders the case description as Markdown", async () => {
    const doc = {
      cases: [
        {
          id: "case-1",
          title: "Dossier",
          description: "### Overview\n\n- first point\n- second point",
          events: ["ev-1", "ev-2"],
        },
      ],
      events: [
        { id: "ev-1", title: "Located", location: { lat: 48.5, lng: 35.1 }, sources: [] },
        { id: "ev-2", title: "Floating", sources: [] },
      ],
      sources: [],
    };
    const { container } = render(<OsaImportCard username="ana" />);
    pickFile(container, makeJsonFile(doc));

    expect(await screen.findByRole("heading", { name: "Dossier" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(
      expect.arrayContaining(["first point", "second point"]),
    );
    expect(screen.queryByText(/###/)).toBeNull();
    expect(screen.getByRole("alert")).toHaveTextContent("1 event in this file has no location");
    expect(screen.getByRole("button", { name: "Import" })).toBeDisabled();
  });

  it("redirects multi-event non-case imports to drafts queue or event page, and shows errors on 422", async () => {
    const multiDoc = {
      events: [
        {
          id: "ev-1",
          title: "Event one",
          location: { lat: 48.1, lng: 35.1 },
          topics: ["Q110999040"],
          sources: [],
        },
        {
          id: "ev-2",
          title: "Event two",
          location: { lat: 48.2, lng: 35.2 },
          topics: ["Q110999040"],
          sources: [],
        },
      ],
      sources: [],
    };
    const file = makeJsonFile(multiDoc, "multi.osa.json");

    // 1. Server validation error renders structured issues.
    importOsaFile.mockRejectedValueOnce(
      new OsaImportError(
        "Invalid schema",
        422,
        "invalid_osa_document",
        false,
        plainError("Invalid schema"),
        [{ code: "schema", path: "$.events[0]", message: "Missing authors" }],
      ),
    );
    const { container } = render(<OsaImportCard username="ana" />);
    pickFile(container, file);

    expect(await screen.findByText("Event one")).toBeInTheDocument();
    // Both events already have conflicts -> Default conflict card stays hidden.
    expect(screen.queryByRole("combobox", { name: "Default conflict" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid schema");
    expect(screen.getByText("$.events[0]")).toBeInTheDocument();

    // 2. Draft events redirect to drafts queue.
    importOsaFile.mockResolvedValueOnce({
      events: { created: 2, updated: 0, skipped: 0 },
      cases: { created: 0, updated: 0, skipped: 0 },
      sources: { created: 0, reused: 0 },
      warnings: [],
      created_event_ids: [],
      draft_event_ids: ["d1", "d2"],
      created_case_ids: [],
      created_source_ids: [],
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(routerPush).toHaveBeenCalledWith("/profile/ana/drafts"));

    // 3. Skip-only response shows Import complete banner and Callout warnings.
    routerPush.mockReset();
    importOsaFile.mockResolvedValueOnce({
      events: { created: 0, updated: 0, skipped: 2 },
      cases: { created: 0, updated: 0, skipped: 0 },
      sources: { created: 0, reused: 0 },
      warnings: ["All events were skipped because newer copies exist."],
      created_event_ids: [],
      draft_event_ids: [],
      created_case_ids: [],
      created_source_ids: [],
    });
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("Events: 2 skipped");
    expect(status).toHaveTextContent("All events were skipped because newer copies exist.");
    expect(routerPush).not.toHaveBeenCalled();
  });

  it("previews sources-only packages for Import as sources and Submit an event", async () => {
    const doc = {
      events: [],
      sources: [
        {
          id: "s1",
          title: "Drone clip",
          capture_device: "drone",
          links: [{ url: "https://t.me/channel/42" }],
        },
      ],
    };
    const file = makeJsonFile(doc, "sources.osa.json");

    importOsaFile.mockResolvedValueOnce({
      events: { created: 0, updated: 0, skipped: 0 },
      cases: { created: 0, updated: 0, skipped: 0 },
      sources: { created: 1, reused: 0 },
      warnings: [],
      created_event_ids: [],
      draft_event_ids: [],
      created_case_ids: [],
      created_source_ids: ["src-99"],
    });

    const { container } = render(<OsaImportCard username="ana" />);
    pickFile(container, file);

    expect(await screen.findByText("Drone clip")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Import as sources" }));
    await waitFor(() => expect(routerPush).toHaveBeenCalledWith("/sources/src-99"));

    routerPush.mockReset();
    fireEvent.click(screen.getByRole("button", { name: "Submit an event" }));
    await waitFor(() => expect(routerPush).toHaveBeenCalledWith("/submit?mode=single"));
    const handoff = consumeSubmitHandoff();
    expect(handoff?.label).toBe("Loaded from sources.osa.json");
    expect(handoff?.draft.sources[0].title).toBe("Drone clip");
  });
});
