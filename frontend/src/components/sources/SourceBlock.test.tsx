import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TAPPABLE_HOVER } from "@/components/ui/styles";
import { SourceBlock, SourceBlocks, sourceVersionPills } from "./SourceBlock";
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

function renderBlock(
  overrides: Partial<Source> = {},
  props: { href?: string; linkToSource?: boolean } = {},
) {
  render(<SourceBlock source={source(overrides)} index={0} alt={ALT} {...props} />);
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
    const sections = block.querySelectorAll(":scope > div");
    expect(sections[1]?.textContent).toContain("Role");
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

  it("shows no Capture device row for a source with no device, even with a file", () => {
    const block = within(renderBlock({ media: IMAGE, capture_device: null }));
    expect(block.queryByText("Capture device")).toBeNull();
    expect(block.queryByText("Photo")).toBeNull();
  });

  it("shows no Capture device row for a source with no device and no file", () => {
    expect(within(renderBlock()).queryByText("Capture device")).toBeNull();
  });

  it("uses the source position as the header fallback when untitled and renders no Title row", () => {
    const block = renderBlock();
    expect(within(block).getByRole("heading", { name: "Source 1" })).toBeInTheDocument();
    expect(within(block).queryByText("Title")).toBeNull();
  });

  it("renders a header subtitle under the heading when provided", () => {
    render(
      <SourceBlock
        source={source({ id: "s1", title: "Locked clip" })}
        index={0}
        alt={ALT}
        linkToSource={false}
        subtitle={<p>Owned by bob (read-only)</p>}
      />,
    );
    const block = screen.getByRole("region", { name: "Source 1" });
    const heading = within(block).getByRole("heading", { name: "Locked clip" });
    const subtitle = within(block).getByText("Owned by bob (read-only)");
    expect(heading.parentElement).toContainElement(subtitle);
  });

  it("shows the source title directly in the neutral card header and links persisted sources by default", () => {
    const block = renderBlock({ id: "s1", title: "Drone footage of the strike" });
    const heading = within(block).getByRole("heading", { name: "Drone footage of the strike" });
    expect(heading).toBeInTheDocument();
    expect(heading).toHaveClass("text-neutral-200");
    expect(heading).not.toHaveClass("text-orange-400");
    expect(within(heading).queryByRole("link")).toBeNull();
    expect(within(block).getByRole("link", { name: "Drone footage of the strike" })).toHaveAttribute(
      "href",
      "/sources/s1",
    );
    expect(within(block).queryByText("Title")).toBeNull();
  });

  it("omits the cover link when linkToSource is false or the source is a snapshot", () => {
    const { unmount } = render(
      <SourceBlock
        source={source({ id: "s1", title: "Static source" })}
        index={0}
        alt={ALT}
        linkToSource={false}
      />,
    );
    const block = screen.getByRole("region", { name: "Source 1" });
    expect(within(block).queryByRole("link", { name: "Static source" })).toBeNull();
    expect(block).not.toHaveClass("hover:border-orange-500/40");
    unmount();

    const snap = renderBlock({ id: "v1-0", title: "Snapshot source" });
    expect(within(snap).queryByRole("link", { name: "Snapshot source" })).toBeNull();
  });

  it("renders a clickable block with stretched cover link and lifted controls when href is set", () => {
    const block = renderBlock(
      {
        id: "s1",
        title: "Drone footage",
        media: IMAGE,
        capture_position: { lat: 48.02, lng: 37.79 },
      },
      { href: "/sources/s1" },
    );
    const coverLink = within(block).getByRole("link", { name: "Drone footage" });
    expect(coverLink).toHaveAttribute("href", "/sources/s1");
    expect(coverLink).toHaveClass("absolute", "inset-0", "z-10");
    for (const cls of TAPPABLE_HOVER.split(" ")) {
      expect(block).toHaveClass(cls);
    }
    expect(within(block).getByRole("button", { name: "Export Source 1" }).closest(".z-20")).not.toBeNull();
    expect(within(block).getByRole("img", { name: ALT }).closest(".z-20")).not.toBeNull();
    expect(within(block).getByRole("list", { name: "Links of source 1" })).toHaveClass("relative", "z-20");
    expect(within(block).getByRole("button", { name: "Copy coordinates" }).closest(".z-20")).not.toBeNull();
    expect(within(block).getByRole("button", { name: "What is the source role?" }).closest(".z-20")).not.toBeNull();
  });

  it("renders a clickable compact block with neutral heading and lifted controls when href is set", () => {
    render(
      <SourceBlock
        source={source({
          id: "s1",
          title: "Street footage",
          media: IMAGE,
          capture_position: { lat: 48.02, lng: 37.79 },
        })}
        index={0}
        alt={ALT}
        href="/sources/s1"
        compact
      />,
    );
    const block = screen.getByRole("region", { name: "Source 1" });
    const heading = within(block).getByRole("heading", { name: "Street footage" });
    expect(heading).toHaveClass("text-neutral-200");
    expect(heading).not.toHaveClass("text-orange-400");
    expect(within(heading).queryByRole("link")).toBeNull();
    const coverLink = within(block).getByRole("link", { name: "Street footage" });
    expect(coverLink).toHaveAttribute("href", "/sources/s1");
    expect(coverLink).toHaveClass("absolute", "inset-0", "z-10");
    for (const cls of TAPPABLE_HOVER.split(" ")) {
      expect(block).toHaveClass(cls);
    }
    expect(within(block).getByRole("img", { name: ALT }).closest(".z-20")).not.toBeNull();
    expect(within(block).getByRole("list", { name: "Links of source 1" })).toHaveClass("relative", "z-20");
    expect(within(block).getByRole("button", { name: "Copy coordinates" }).closest(".z-20")).not.toBeNull();
  });

  it("hides every row without a value", () => {
    const block = renderBlock({ links: [] });
    expect(rowLabels(block)).toEqual(["Role"]);
  });

  it("lists the rows in order when every field is set", () => {
    const block = renderBlock({
      title: "Footage",
      media: IMAGE,
      clips: [{ start_s: 3.5, end_s: 8.0 }],
      capture_device: "drone",
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: "2026-06-01T10:05:00Z",
          posted_at_precision: "instant",
          archived: null,
        },
      ],
      captured_at: "2026-06-01T09:30:00Z",
      capture_position: { lat: 48.02, lng: 37.79 },
      tags: [{ id: "t1", name: "armor" }],
    });
    expect(within(block).getByRole("heading", { name: "Footage" })).toBeInTheDocument();
    // The table's order, less the file (lead slot), title (card header) and graphic flag (gate).
    const { file: _file, title: _title, is_graphic: _graphic, ...rows } = SOURCE_FIELDS;
    expect(rowLabels(block)).toEqual(
      Object.values(rows).map(({ label }) =>
        label === SOURCE_FIELDS.links.label ? `${label} (1)` : label
      )
    );
    expect(within(block).getByText("1 Jun 2026, 09:30 UTC")).toBeInTheDocument();
    expect(within(block).getByText("48.0200, 37.7900")).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Copy coordinates" })).toBeInTheDocument();
    expect(within(block).getByText("armor")).toBeInTheDocument();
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

  it("shows the post date alone for a day-precision link and omits 00:00 UTC for midnight captures", () => {
    const block = renderBlock({
      captured_at: "2026-01-12T00:00:00Z",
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
    expect(rowValue(block, "Captured")).toBe("12 Jan 2026");
  });

  it("keeps 00:00 UTC on an instant-precision link at midnight and deduplicates Posted by rendered text", () => {
    const { unmount } = render(
      <SourceBlock
        source={source({
          links: [
            {
              url: "https://t.me/channel/1",
              posted_at: "2026-01-13T00:00:00Z",
              posted_at_precision: "day",
              archived: null,
            },
            {
              url: "https://t.me/channel/2",
              posted_at: "2026-01-13T00:00:00+00:00",
              posted_at_precision: "day",
              archived: null,
            },
          ],
        })}
        index={0}
        alt={ALT}
      />,
    );
    expect(rowValue(screen.getByRole("region", { name: "Source 1" }), "Posted")).toBe("13 Jan 2026");
    unmount();

    const instantBlock = renderBlock({
      links: [
        {
          url: "https://t.me/channel/3",
          posted_at: "2026-01-13T00:00:00Z",
          posted_at_precision: "instant",
          archived: null,
        },
      ],
    });
    expect(rowValue(instantBlock, "Posted")).toBe("13 Jan 2026, 00:00 UTC");
  });

  it("omits the Posted row when every link has no post time", () => {
    const block = renderBlock({ captured_at: "2026-05-22T09:00:00Z" });
    expect(rowLabels(block)).toEqual(["Role", "Links (1)", "Captured"]);
    expect(within(block).queryByText("Posted")).toBeNull();
    expect(within(block).queryByText("Unknown")).toBeNull();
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

  it("reads links posted at the same time as one value, and omits Posted when all are unknown", () => {
    const { unmount } = render(
      <SourceBlock
        source={source({
          links: [
            {
              url: "https://t.me/channel/12345",
              posted_at: "2026-06-01T10:05:00Z",
              posted_at_precision: "instant",
              archived: null,
            },
            {
              url: "https://www.youtube.com/watch?v=abc",
              posted_at: "2026-06-01T10:05:00Z",
              posted_at_precision: "instant",
              archived: null,
            },
          ],
        })}
        index={0}
        alt={ALT}
      />,
    );
    expect(rowValue(screen.getByRole("region", { name: "Source 1" }), "Posted")).toBe(
      "1 Jun 2026, 10:05 UTC",
    );
    unmount();

    const unknownBlock = renderBlock({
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
    expect(within(unknownBlock).queryByText("Posted")).toBeNull();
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

describe("sourceVersionPills", () => {
  it("names an earlier version and links the current one", () => {
    render(<>{sourceVersionPills(source({ head_id: "head", version_no: 1, current_version_no: 3 }))}</>);

    expect(screen.getByText("Version 1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Version 3 is current" })).toHaveAttribute(
      "href",
      "/sources/head",
    );
  });

  it("labels a superseded v0 version as Draft", () => {
    render(<>{sourceVersionPills(source({ head_id: "head", version_no: 0, is_draft: true, current_version_no: 1 }))}</>);

    expect(screen.getByText("Draft")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Version 1 is current" })).toHaveAttribute(
      "href",
      "/sources/head",
    );
  });

  it("marks nothing on a current version", () => {
    expect(sourceVersionPills(source({ version_no: 2 }))).toBeNull();
  });
});

describe("SourceBlock draft badge", () => {
  it("shows a Draft pill on a v0 source and hides it on v1+", () => {
    const { rerender } = render(
      <SourceBlock source={source({ version_no: 0, is_draft: true })} index={0} alt={ALT} />,
    );
    expect(screen.getByText("Draft")).toBeInTheDocument();

    rerender(<SourceBlock source={source({ version_no: 1, is_draft: false })} index={0} alt={ALT} />);
    expect(screen.queryByText("Draft")).toBeNull();
  });
});

describe("SourceBlock cited clips", () => {
  it("renders a Clips row when the cited source carries clips and omits it when empty", () => {
    const { rerender } = render(
      <SourceBlock
        source={source({
          clips: [
            { start_s: 3.5, end_s: 8.0 },
            { start_s: 14.2, end_s: 19.0 },
          ],
        })}
        index={0}
        alt={ALT}
      />,
    );
    expect(screen.getByText("Clips")).toBeInTheDocument();
    expect(screen.getByText("0:03.5 -> 0:08.0")).toBeInTheDocument();
    expect(screen.getByText("0:14.2 -> 0:19.0")).toBeInTheDocument();

    rerender(<SourceBlock source={source({ clips: null })} index={0} alt={ALT} />);
    expect(screen.queryByText("Clips")).toBeNull();
  });
});
