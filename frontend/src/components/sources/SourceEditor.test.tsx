import { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  CAPTURE_DEVICE_LABELS,
  newSourceDraft,
  SOURCE_FIELDS,
  sourceDraftFrom,
  type CaptureDevice,
  type LinkPost,
  type SourceDraft,
} from "@/lib/sources";
import { source } from "@/test/eventDetail";
import type { Tag } from "@/types";

import { SourceEditor, type SourceEditorInvalid } from "./SourceEditor";
import { pickOption } from "@/test/options";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

const SNAPSHOT_PLACEHOLDER =
  "Paste a snapshot link (web.archive.org, archive.today, ghostarchive.org)";

const FILE = {
  id: "m1",
  role: "source" as const,
  kind: "image" as const,
  sha256: "0",
  storage_url: "https://cdn/x.jpg",
};

/** A stateful host, so edits round-trip through the draft as they do in the form. */
function Host({
  initial,
  invalid,
  onPickFile = () => {},
  onImportLink = () => {},
}: {
  initial: SourceDraft;
  invalid?: SourceEditorInvalid;
  onPickFile?: (file: File) => void;
  onImportLink?: (post: LinkPost) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const [tags, setTags] = useState<Tag[]>([{ id: "t1", name: "armor" }]);
  return (
    <>
      <SourceEditor
        draft={draft}
        index={0}
        update={(patch) => setDraft((d) => ({ ...d, ...patch }))}
        onPickFile={onPickFile}
        onImportLink={onImportLink}
        tags={tags}
        setTags={setTags}
        invalid={invalid}
      />
      <output data-testid="draft">{JSON.stringify(draft)}</output>
    </>
  );
}

const deviceField = () => screen.getByRole("combobox", { name: "Source 1 capture device" });
/** Picks a capture device by its value. */
const pickDevice = (device: CaptureDevice) =>
  pickOption(deviceField(), CAPTURE_DEVICE_LABELS[device]);

const details = () => screen.getByRole("button", { name: "Capture details" });
const openDetails = () => fireEvent.click(details());

const draftNow = (): SourceDraft =>
  JSON.parse(screen.getByTestId("draft").textContent ?? "{}") as SourceDraft;

describe("SourceEditor", () => {
  it("starts a new source as a direct one with one blank link and no file", () => {
    render(<Host initial={newSourceDraft()} />);
    expect(screen.getByRole("region", { name: "Source 1" })).toBeInTheDocument();
    expect(draftNow().role).toBe("direct");
    expect(screen.getByRole("combobox", { name: "Source 1 role" })).toHaveValue("Direct");
    expect(screen.getByLabelText("Source 1 link 1")).toHaveValue("");
    expect(draftNow().captureDevice).toBeNull();
    // Blank link rows hide Posted date, Time (UTC) and Archive until a URL is typed.
    expect(screen.queryByLabelText(/^Posted date/)).toBeNull();
    expect(screen.queryByLabelText(/^Posted time \(UTC\)/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Archive / })).toBeNull();
  });

  it("picks and clears a capture device directly on a source without a file", () => {
    render(<Host initial={newSourceDraft()} />);
    expect(deviceField()).toBeVisible();
    pickDevice("drone");
    expect(draftNow().captureDevice).toBe("drone");
    expect(deviceField()).toHaveValue("Drone");

    fireEvent.click(screen.getByRole("button", { name: "Remove Drone" }));
    expect(draftNow().captureDevice).toBeNull();
    expect(deviceField()).toHaveValue("");
  });

  it("shows the provider's reopening help and credit as a satellite link is typed", async () => {
    vi.useFakeTimers();
    const earth = "https://earth.google.com/web/@47.09,37.54,50a";
    apiFetch.mockResolvedValue({
      links: [
        {
          url: earth,
          provider: {
            id: "google_earth",
            name: "Google Earth web",
            group: "accepted",
            credit: "Google",
            help: "Step to the capture day and copy the link.",
          },
        },
      ],
      warnings: [{ code: "permalink_shape", message: "No imagery date.", url: earth }],
    });
    try {
      render(<Host initial={newSourceDraft()} />);
      pickDevice("satellite");
      fireEvent.change(screen.getByLabelText("Source 1 link 1"), { target: { value: earth } });
      await act(async () => {
        vi.advanceTimersByTime(500);
      });
      expect(apiFetch).toHaveBeenCalledTimes(1);
      expect(screen.getByText("Step to the capture day and copy the link.")).toBeInTheDocument();
      expect(screen.getByText("Credit: Google")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("hands a picked file to the list, which uploads it", () => {
    const onPickFile = vi.fn();
    render(<Host initial={newSourceDraft()} onPickFile={onPickFile} />);
    const file = new File(["x"], "clip.mp4", { type: "video/mp4" });
    fireEvent.change(document.querySelector('input[type="file"]')!, {
      target: { files: [file] },
    });
    expect(onPickFile).toHaveBeenCalledWith(file);
  });

  it("says a file is uploading, and why an upload failed", () => {
    const file = new File(["x"], "clip.mp4", { type: "video/mp4" });
    const { unmount } = render(
      <Host initial={{ ...newSourceDraft(), file: { state: "uploading", file, token: 1 } }} />
    );
    expect(screen.getByText(/Uploading clip\.mp4/)).toBeInTheDocument();
    unmount();
    render(
      <Host
        initial={{ ...newSourceDraft(), file: { state: "failed", name: file.name, error: "Too large." } }}
      />
    );
    expect(screen.getByRole("alert")).toHaveTextContent("clip.mp4: Too large.");
  });

  it("offers each importable link row's file import while the source has no file", () => {
    const onImportLink = vi.fn();
    const url = "https://t.me/channel/12345";
    const draft = newSourceDraft();
    const link = (u: string) => ({ ...draft.links[0], url: u });
    const { unmount } = render(
      <Host
        initial={{ ...draft, links: [link(url), link("https://example.com/article")] }}
        onImportLink={onImportLink}
      />
    );
    const imports = screen.getAllByRole("button", { name: /^Import the file of/ });
    expect(imports).toHaveLength(1);
    fireEvent.click(imports[0]);
    expect(onImportLink).toHaveBeenCalledWith({ url, index: 0, kinds: [] });
    unmount();

    render(<Host initial={{ ...newSourceDraft(), file: { state: "stored", media: FILE } }} />);
    expect(screen.queryByRole("button", { name: /^Import the file of/ })).toBeNull();
  });

  it("says a link's file is importing", () => {
    const post = { url: "https://x.com/someone/status/1", index: 0, kinds: [] };
    render(<Host initial={{ ...newSourceDraft(), file: { state: "importing", post, token: 1 } }} />);
    expect(screen.getByText(/Importing the file from x\.com/)).toBeInTheDocument();
  });

  it("keeps the capture device when the file is removed", () => {
    render(
      <Host
        initial={{
          ...newSourceDraft(),
          captureDevice: "drone",
          file: { state: "stored", media: FILE },
        }}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove media" }));
    expect(draftNow().file).toBeNull();
    expect(draftNow().captureDevice).toBe("drone");
  });

  it("says nothing of a missing link until a publish attempt flags it", () => {
    render(<Host initial={{ ...newSourceDraft(), file: { state: "stored", media: FILE } }} />);
    expect(screen.queryByText(/^Incomplete/)).toBeNull();
    // The list heads its rows with the count of its links, red while a publish flags it.
    expect(screen.getByText("Links (0)").parentElement!.className).not.toContain("text-red-400");
  });

  it("archives a link from the archive box in its row, beside its post date and time", () => {
    render(<Host initial={newSourceDraft()} />);
    fireEvent.change(screen.getByLabelText("Source 1 link 1"), {
      target: { value: "https://t.me/c/1" },
    });
    expect(screen.getByLabelText("Posted date, source 1, t.me")).toBeInTheDocument();
    expect(screen.getByLabelText("Posted time (UTC), source 1, t.me")).toBeDisabled();
    expect(screen.queryByPlaceholderText(SNAPSHOT_PLACEHOLDER)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Archive source 1, t.me" }));
    fireEvent.change(screen.getByPlaceholderText(SNAPSHOT_PLACEHOLDER), {
      target: { value: "https://archive.ph/abcde" },
    });
    expect(draftNow().links[0]).toMatchObject({
      url: "https://t.me/c/1",
      snapshotUrl: "https://archive.ph/abcde",
    });
    // The pasted snapshot shows in the box as the copy it will be.
    expect(
      screen.getByRole("link", { name: "archive.today copy of source 1, t.me" })
    ).toHaveAttribute("href", "https://archive.ph/abcde");
  });

  it("edits the title directly in the card header without a separate Title body field", () => {
    render(<Host initial={newSourceDraft()} />);
    const titleInput = screen.getByRole("textbox", { name: "Source 1 title" });
    expect(titleInput).toHaveAttribute("placeholder", "Source 1");
    expect(screen.queryByText("Title", { selector: "label" })).toBeNull();
    fireEvent.change(titleInput, { target: { value: "Drone footage" } });
    expect(draftNow().title).toBe("Drone footage");
  });

  it("keeps File, Role and Capture device in one row, and Links above Capture details", () => {
    render(<Host initial={newSourceDraft()} />);
    openDetails();
    const roleField = screen.getByRole("combobox", { name: "Source 1 role" });
    const row = roleField.closest(".grid");
    expect(row).not.toBeNull();
    expect(row).toHaveClass("grid-cols-1", "@sm:grid-cols-2");
    expect(row).toContainElement(deviceField());

    const order = [
      screen.getByRole("textbox", { name: "Source 1 title" }),
      ...[
        SOURCE_FIELDS.file.label,
        SOURCE_FIELDS.role.label,
        SOURCE_FIELDS.capture_device.label,
        SOURCE_FIELDS.links.label,
        "Capture details",
        SOURCE_FIELDS.captured_at.label,
      ].map((text) =>
        screen.getByText(text, { exact: false, selector: "span, label, button" }),
      ),
    ];
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i])).toBe(
        Node.DOCUMENT_POSITION_FOLLOWING,
      );
    }
  });

  it("keeps Capture device visible while secondary fields sit under a closed Capture details on a new source", () => {
    render(<Host initial={newSourceDraft()} />);
    expect(details()).toHaveAttribute("aria-expanded", "false");
    expect(deviceField()).toBeVisible();
    expect(screen.queryByRole("switch", { name: "Source 1 graphic content" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Source 1 tags" })).toBeNull();
    openDetails();
    expect(screen.getByLabelText("Captured", { selector: "input" })).toBeVisible();
    expect(screen.getByLabelText("Time (UTC)", { selector: "input" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "Source 1 graphic content" })).toBeVisible();
  });

  it("enables Time (UTC) once a date is entered and clears it when the date is cleared", () => {
    render(<Host initial={newSourceDraft()} />);
    fireEvent.change(screen.getByLabelText("Source 1 link 1"), {
      target: { value: "https://t.me/c/1" },
    });
    const postedDate = screen.getByLabelText("Posted date, source 1, t.me");
    const postedTime = screen.getByLabelText("Posted time (UTC), source 1, t.me");
    expect(postedTime).toBeDisabled();

    fireEvent.change(postedDate, { target: { value: "2026-05-09" } });
    expect(postedTime).toBeEnabled();
    fireEvent.change(postedTime, { target: { value: "14:20" } });
    expect(draftNow().links[0]).toMatchObject({ postedDate: "2026-05-09", postedTime: "14:20" });

    fireEvent.change(postedDate, { target: { value: "" } });
    expect(postedTime).toBeDisabled();
    expect(draftNow().links[0]).toMatchObject({ postedDate: "", postedTime: "" });

    openDetails();
    const capturedDate = screen.getByLabelText("Captured", { selector: "input" });
    const capturedTime = screen.getByLabelText("Time (UTC)", { selector: "input" });
    expect(capturedTime).toBeDisabled();

    fireEvent.change(capturedDate, { target: { value: "2026-05-08" } });
    expect(capturedTime).toBeEnabled();
    fireEvent.change(capturedTime, { target: { value: "09:15" } });
    expect(draftNow()).toMatchObject({ capturedDate: "2026-05-08", capturedTime: "09:15" });

    fireEvent.change(capturedDate, { target: { value: "" } });
    expect(capturedTime).toBeDisabled();
    expect(draftNow()).toMatchObject({ capturedDate: "", capturedTime: "" });
  });

  it("starts Capture details closed when only capture device is set, and opens it for its own fields", () => {
    const { unmount } = render(<Host initial={{ ...newSourceDraft(), captureDevice: "drone" }} />);
    expect(details()).toHaveAttribute("aria-expanded", "false");
    expect(deviceField()).toHaveValue("Drone");
    unmount();

    const { unmount: unmountCaptured } = render(
      <Host initial={{ ...newSourceDraft(), capturedDate: "2026-01-01", capturedTime: "10:00" }} />,
    );
    expect(details()).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Captured", { selector: "input" })).toHaveValue("2026-01-01");
    expect(screen.getByLabelText("Time (UTC)", { selector: "input" })).toHaveValue("10:00");
    unmountCaptured();

    const { unmount: unmountPos } = render(
      <Host initial={{ ...newSourceDraft(), captureLat: "48.1" }} />,
    );
    expect(details()).toHaveAttribute("aria-expanded", "true");
    unmountPos();

    const { unmount: unmountTags } = render(
      <Host initial={{ ...newSourceDraft(), tagIds: ["t1"] }} />,
    );
    expect(details()).toHaveAttribute("aria-expanded", "true");
    unmountTags();

    render(<Host initial={{ ...newSourceDraft(), isGraphic: true }} />);
    expect(details()).toHaveAttribute("aria-expanded", "true");
  });

  it("opens the copy a stored link carries, and still offers to replace it", () => {
    const stored = source({
      links: [
        {
          url: "https://t.me/c/1",
          posted_at: null,
          posted_at_precision: "instant",
          archived: {
            url: "https://archive.ph/abcde",
            provider: "archive_today",
            archived_at: "2026-06-01T00:00:00Z",
          },
        },
      ],
    });
    render(<Host initial={sourceDraftFrom(stored)} />);
    expect(
      screen.getByRole("link", { name: "archive.today copy of source 1, t.me" })
    ).toHaveAttribute("href", "https://archive.ph/abcde");
    // The paste line starts closed, holding the stored copy the write posts back.
    expect(screen.queryByPlaceholderText(SNAPSHOT_PLACEHOLDER)).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "Replace the archived copy of source 1, t.me" })
    );
    expect(screen.getByPlaceholderText(SNAPSHOT_PLACEHOLDER)).toHaveValue(
      "https://archive.ph/abcde"
    );
  });

  it("names each link by its position once the source holds several", () => {
    render(<Host initial={newSourceDraft()} />);
    fireEvent.change(screen.getByLabelText("Source 1 link 1"), {
      target: { value: "https://t.me/c/1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add a link to source 1" }));
    fireEvent.change(screen.getByLabelText("Source 1 link 2"), {
      target: { value: "https://t.me/c/2" },
    });
    expect(screen.getByRole("button", { name: "Archive source 1, link 2, t.me" })).toBeInTheDocument();
  });

  it("flags a source with no URL when flagged invalid", () => {
    render(
      <Host
        initial={{ ...newSourceDraft(), file: null }}
        invalid={{ link: true }}
      />
    );
    expect(screen.getByText("Links (0)").parentElement!.className).toContain("text-red-400");
  });

  it("picks a tag of the shared catalogue for this source and removes it", () => {
    render(<Host initial={newSourceDraft()} />);
    openDetails();
    const field = screen.getByRole("combobox", { name: "Source 1 tags" });
    fireEvent.change(field, { target: { value: "arm" } });
    fireEvent.click(screen.getByRole("option", { name: "armor" }));
    expect(draftNow().tagIds).toEqual(["t1"]);
    fireEvent.click(screen.getByRole("button", { name: "Remove armor" }));
    expect(draftNow().tagIds).toEqual([]);
  });

  it("offers the graphic switch on a new source", () => {
    render(<Host initial={newSourceDraft()} />);
    openDetails();
    const toggle = screen.getByRole("switch", { name: "Source 1 graphic content" });
    expect(toggle).toBeEnabled();
    fireEvent.click(toggle);
    expect(draftNow().isGraphic).toBe(true);
  });

  it("locks the graphic switch on an already-flagged stored source", () => {
    render(<Host initial={sourceDraftFrom(source({ is_graphic: true }))} />);
    const toggle = screen.getByRole("switch", { name: "Source 1 graphic content" });
    expect(toggle).toBeChecked();
    expect(toggle).toBeDisabled();
    expect(screen.getByText("admin only to unset")).toBeInTheDocument();
    // What the flag does, and who removes it, is the `?` beside it.
    expect(screen.getByRole("button", { name: "What does the graphic flag do?" })).toBeInTheDocument();
  });
});

describe("SourceEditor as a site source", () => {
  it("explains the required capture time, not the optional one of an event source", () => {
    render(
      <SourceEditor
        draft={{ ...newSourceDraft(), captureDevice: "satellite", role: "context" }}
        index={0}
        variant="site-source"
        name="Source 1"
        update={() => {}}
        onPickFile={() => {}}
        onImportLink={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "When was the source captured?" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "What is the capture time?" })).not.toBeInTheDocument();
  });

  it("imports the file of a post link, like an event source", () => {
    const onImportLink = vi.fn();
    const url = "https://x.com/someone/status/1";
    const draft = newSourceDraft();
    render(
      <SourceEditor
        draft={{
          ...draft,
          captureDevice: "satellite",
          role: "context",
          links: [{ ...draft.links[0], url }],
        }}
        index={0}
        variant="site-source"
        name="Source 1"
        update={() => {}}
        onPickFile={() => {}}
        onImportLink={onImportLink}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Import the file of/ }));
    expect(onImportLink).toHaveBeenCalledWith({ url, index: 0, kinds: [] });
  });
});

describe("SourceEditor cited clips", () => {
  it("shows Edit clips and Clear for an event video source and hides them on standalone source", () => {
    const update = vi.fn();
    const videoDraft = {
      ...newSourceDraft(),
      clips: [{ start_s: 3.5, end_s: 8.0 }],
      file: {
        state: "stored" as const,
        media: {
          id: "m-vid",
          storage_url: "https://media.test/clip.mp4",
          kind: "video" as const,
          role: "source" as const,
          sha256: "a".repeat(64),
          original_sha256: null,
          mime: "video/mp4",
          original_filename: "clip.mp4",
        },
      },
    };
    const { rerender } = render(
      <SourceEditor
        draft={videoDraft}
        index={0}
        update={update}
        onPickFile={() => {}}
        onImportLink={() => {}}
      />,
    );
    expect(screen.getByText("0:03.5 -> 0:08.0")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit clips" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(update).toHaveBeenCalledWith({ clips: null });

    rerender(
      <SourceEditor
        draft={videoDraft}
        index={0}
        variant="source"
        update={update}
        onPickFile={() => {}}
        onImportLink={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: "Edit clips" })).not.toBeInTheDocument();
  });
});
