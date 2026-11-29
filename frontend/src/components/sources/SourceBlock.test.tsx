import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SourceBlock, SourceBlocks } from "./SourceBlock";
import { source } from "@/test/eventDetail";
import { SOURCE_FIELDS, type Source } from "@/lib/sources";

const ALT = "Strike on a depot";

const IMAGE = {
  id: "m1",
  role: "source" as const,
  storage_url: "/local-storage/evidence.jpg",
  kind: "image" as const,
  sha256: "0".repeat(64),
};

const ARCHIVED = {
  url: "https://web.archive.org/web/2026/https://t.me/channel/12345",
  provider: "wayback" as const,
  archived_at: "2026-06-02T00:00:00Z",
};

function renderBlock(overrides: Partial<Source> = {}) {
  render(<SourceBlock source={source(overrides)} index={0} alt={ALT} />);
  return screen.getByRole("region", { name: "Source 1" });
}

// Each row's label, in render order.
const rowLabels = (block: HTMLElement) =>
  Array.from(block.querySelectorAll(":scope > div > span:first-child")).map((n) =>
    n.textContent?.trim()
  );

// The value beside a row's label.
const rowValue = (block: HTMLElement, label: string) =>
  Array.from(block.querySelectorAll(":scope > div"))
    .find((row) => row.querySelector("span:first-child")?.textContent?.trim() === label)
    ?.lastElementChild?.textContent;

describe("SourceBlock", () => {
  it("shows the file above the rows", () => {
    const block = renderBlock({ media: IMAGE, capture_device: "drone" });
    const img = within(block).getByRole("img", { name: ALT });
    const roleLabel = within(block).getByText("Role");
    expect(img.compareDocumentPosition(roleLabel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(block).queryByText("No file")).toBeNull();
    expect(within(block).getByText("Drone · photo")).toBeInTheDocument();
  });

  it("shows no imagery warning on a satellite source", () => {
    const block = renderBlock({
      capture_device: "satellite",
      role: "context",
      warnings: [{ code: "capture_date_missing", message: "Give the capture date.", url: null }],
    });
    expect(within(block).queryByText("Give the capture date.")).toBeNull();
  });

  it("shows a No file box and the capture device alone without a file", () => {
    const block = renderBlock({ capture_device: "drone" });
    expect(within(block).getByText("No file")).toBeInTheDocument();
    expect(within(block).queryByRole("img")).toBeNull();
    expect(within(block).getByText("Drone")).toBeInTheDocument();
  });

  it("shows no file area on a context source without a file", () => {
    const block = renderBlock({ role: "context", capture_device: null });
    expect(within(block).queryByText("No file")).toBeNull();
    expect(rowLabels(block)[0]).toBe("Role");
    // Header is followed directly by the rows, with no file container between them.
    expect(block.children[1]?.textContent).toContain("Role");
  });

  it("shows the OSA export menu when the source has a persisted id and links or media", () => {
    const block = renderBlock({ id: "src-1" });
    expect(within(block).getByRole("button", { name: "Export Source 1" })).toBeInTheDocument();
  });

  it("omits the OSA export menu when the source has no id, is a snapshot, or has no content", () => {
    const { unmount: u1 } = render(<SourceBlock source={source({ id: "" })} index={0} alt={ALT} />);
    expect(screen.queryByRole("button", { name: "Export Source 1" })).toBeNull();
    u1();

    const { unmount: u2 } = render(
      <SourceBlock source={source({ id: "v1-0" })} index={0} alt={ALT} />,
    );
    expect(screen.queryByRole("button", { name: "Export Source 1" })).toBeNull();
    u2();

    render(<SourceBlock source={source({ links: [], media: null })} index={0} alt={ALT} />);
    expect(screen.queryByRole("button", { name: "Export Source 1" })).toBeNull();
  });

  it("keeps the file area of a context source that has a file", () => {
    const block = renderBlock({ role: "context", media: IMAGE });
    expect(within(block).getByRole("img", { name: ALT })).toBeInTheDocument();
  });

  it("omits an unset capture device, leaving the file's kind alone", () => {
    expect(within(renderBlock({ media: IMAGE })).getByText("Photo")).toBeInTheDocument();
  });

  it("shows no Capture device row for a source with no device and no file", () => {
    expect(within(renderBlock()).queryByText("Capture device")).toBeNull();
  });

  it("drops the Title row for an empty title, like every row without a value", () => {
    expect(within(renderBlock()).queryByText("Title")).toBeNull();
  });

  it("shows the title when set", () => {
    expect(
      within(renderBlock({ title: "Drone footage of the strike" })).getByText(
        "Drone footage of the strike"
      )
    ).toBeInTheDocument();
  });

  it("hides every row without a value", () => {
    const block = renderBlock({ links: [] });
    expect(rowLabels(block)).toEqual(["Role"]);
  });

  it("lists the rows in order when every field is set", () => {
    const block = renderBlock({
      title: "Footage",
      media: { ...IMAGE, credit: "Agency", license: "CC-BY-4.0" },
      capture_device: "drone",
      captured_at: "2026-06-01T09:30:00Z",
      capture_position: { lat: 48.02, lng: 37.79 },
      tags: [{ id: "t1", name: "armor" }],
      publisher: { name: "Channel One", platform: "Telegram", url: "https://t.me/channelone" },
      license: "CC-BY-SA-4.0",
    });
    // The table's order, less the file (the lead slot) and the graphic flag (the gate).
    const { file: _file, is_graphic: _graphic, ...rows } = SOURCE_FIELDS;
    expect(rowLabels(block)).toEqual(
      Object.values(rows).map(({ label }) =>
        label === SOURCE_FIELDS.links.label ? `${label} (1)` : label
      )
    );
    expect(within(block).getByText("1 Jun 2026, 09:30 UTC")).toBeInTheDocument();
    expect(within(block).getByText("48.0200, 37.7900")).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Copy coordinates" })).toBeInTheDocument();
    expect(within(block).getByText("armor")).toBeInTheDocument();
    expect(within(block).getByRole("link", { name: "Channel One" })).toHaveAttribute(
      "href",
      "https://t.me/channelone"
    );
    expect(within(block).getByText(/Telegram/)).toBeInTheDocument();
    expect(within(block).getByText("CC-BY-SA-4.0")).toBeInTheDocument();
    expect(within(block).getByText("Agency")).toBeInTheDocument();
    expect(within(block).getByText("CC-BY-4.0")).toBeInTheDocument();
  });

  it("renders a plain publisher name without a URL and omits unset OSA rows", () => {
    const block = renderBlock({
      links: [],
      publisher: { name: "Local wire", platform: null, url: null },
    });
    expect(rowLabels(block)).toEqual(["Role", "Publisher"]);
    expect(within(block).getByText("Local wire")).toBeInTheDocument();
    expect(within(block).queryByRole("link")).toBeNull();
    expect(within(block).queryByText("License")).toBeNull();
    expect(within(block).queryByText("Media credit")).toBeNull();
    expect(within(block).queryByText("Media license")).toBeNull();
  });

  it("shows one link by its host, with its archived copy and post time", () => {
    const block = renderBlock({
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: "2026-06-01T10:05:00Z",
          posted_at_precision: "instant",
          archived: ARCHIVED,
        },
      ],
    });
    expect(within(block).getByText("Links (1)")).toBeInTheDocument();
    const link = within(block).getByRole("link", { name: "t.me" });
    expect(link).toHaveAttribute("href", "https://t.me/channel/12345");
    expect(link).toHaveAttribute("title", "https://t.me/channel/12345");
    expect(rowValue(block, "Posted")).toBe("1 Jun 2026, 10:05 UTC");
    expect(
      within(block).getByRole("link", { name: "Wayback Machine copy of source 1, t.me" })
    ).toHaveAttribute("href", ARCHIVED.url);
  });

  it("shows the post date alone for a value at midnight UTC, the API's date-only form", () => {
    const block = renderBlock({
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: "2026-01-13T00:00:00Z",
          posted_at_precision: "day",
          archived: null,
        },
      ],
    });
    expect(rowValue(block, "Posted")).toBe("13 Jan 2026");
  });

  it("gives an unknown post time its own Posted row, apart from Captured", () => {
    const block = renderBlock({ captured_at: "2026-05-22T09:00:00Z" });
    expect(rowLabels(block)).toEqual(["Role", "Links (1)", "Posted", "Captured"]);
    expect(rowValue(block, "Posted")).toBe("Unknown");
    expect(rowValue(block, "Captured")).toBe("22 May 2026, 09:00 UTC");
  });

  it("counts several links, one item each", () => {
    const block = renderBlock({
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: "2026-06-01T10:05:00Z",
          posted_at_precision: "instant",
          archived: ARCHIVED,
        },
        {
          url: "https://www.youtube.com/watch?v=abc",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
      ],
    });
    expect(within(block).getByText("Links (2)")).toBeInTheDocument();
    const items = within(within(block).getByRole("list", { name: "Links of source 1" })).getAllByRole(
      "listitem"
    );
    expect(items).toHaveLength(2);
    expect(within(items[1]).getByRole("link", { name: "youtube.com" })).toBeInTheDocument();
    expect(
      within(items[1]).getByRole("button", {
        name: "No archived copy of source 1, link 2, youtube.com",
      })
    ).toBeDisabled();
    expect(rowValue(block, "Posted")).toBe("t.me · 1 Jun 2026, 10:05 UTCyoutube.com · Unknown");
  });

  it("reads links posted at the same time as one value", () => {
    const block = renderBlock({
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
        {
          url: "https://www.youtube.com/watch?v=abc",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
      ],
    });
    expect(rowValue(block, "Posted")).toBe("Unknown");
  });
});

describe("SourceBlocks", () => {
  it("gives a lone source the whole row, file beside the rows, with no arrows", () => {
    render(<SourceBlocks sources={[source({ media: IMAGE })]} alt={ALT} />);
    expect(screen.getByText("Sources (1)")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Sources" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next source" })).toBeNull();
    const block = screen.getByRole("region", { name: "Source 1" });
    expect(within(block).getByRole("img", { name: ALT })).toBeInTheDocument();
  });

  it("keeps two sources in the scrolling row", () => {
    render(
      <SourceBlocks sources={[source({ id: "s1" }), source({ id: "s2" })]} alt={ALT} />
    );
    expect(screen.getByText("Sources (2)")).toBeInTheDocument();
    const row = screen.getByRole("region", { name: "Sources" });
    expect(within(row).getAllByRole("region", { name: /^Source \d$/ })).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Next source" })).toBeInTheDocument();
  });
});
