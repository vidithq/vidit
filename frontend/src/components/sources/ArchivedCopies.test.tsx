import type { ReactElement } from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  ArchivedCopies,
  ArchiveSnapshotField,
  isSnapshotUrl,
  mismatchedArchiveSnapshots,
  SNAPSHOT_HINT,
  snapshotMismatchForLink,
  snapshotMismatchHeading,
  SnapshotMismatchList,
} from "./ArchivedCopies";
import { SNAPSHOT_HOSTS } from "@/lib/snapshots";
import { blankLink, newSourceDraft, sourceDraftFrom } from "@/lib/sources";
import { BOB, source } from "@/test/eventDetail";

/** The two states of one link's archive affordance: a copy exists, or it does not. */
describe("ArchivedCopies", () => {
  const WAYBACK = "https://web.archive.org/web/20260601120000/https://t.me/channel/1";
  const ARCHIVE_TODAY = "https://archive.ph/abcde";

  const props = { describes: "the source" };

  it("links the copy, named for the service that holds it", () => {
    render(<ArchivedCopies {...props} copy={{ url: WAYBACK, provider: "wayback", archived_at: "2026-06-01T12:00:00Z" }} />);
    expect(
      screen.getByRole("link", { name: "Wayback Machine copy of the source" })
    ).toHaveAttribute("href", WAYBACK);
  });

  it("names the copy for archive.today when that is what holds it", () => {
    render(
      <ArchivedCopies {...props} copy={{ url: ARCHIVE_TODAY, provider: "archive_today", archived_at: "2026-06-01T12:00:00Z" }} />
    );
    expect(
      screen.getByRole("link", { name: "archive.today copy of the source" })
    ).toHaveAttribute("href", ARCHIVE_TODAY);
  });

  it("draws one mark for archiving, whatever the provider and whatever the state", () => {
    // One mark in every state and provider; only colour, interactivity and the
    // accessible name vary.
    const mark = (ui: ReactElement) => {
      const { container, unmount } = render(ui);
      const svg = container.querySelector("svg")?.outerHTML ?? "";
      unmount();
      return svg;
    };
    const drawings = new Set([
      mark(<ArchivedCopies {...props} copy={{ url: WAYBACK, provider: "wayback", archived_at: "2026-06-01T12:00:00Z" }} />),
      mark(
        <ArchivedCopies
          {...props}
          copy={{ url: ARCHIVE_TODAY, provider: "archive_today", archived_at: "2026-06-01T12:00:00Z" }}
        />
      ),
      mark(<ArchivedCopies {...props} copy={null} />),
    ]);

    expect(drawings.size).toBe(1);
    // Pins the drawing: swapping every state to lucide's `History` would still agree.
    expect([...drawings][0]).toContain("lucide-archive");
  });

  it("tells two providers apart by name, drawing them alike", () => {
    // The service lives in the accessible name, so two copies must not announce alike.
    const { unmount } = render(
      <ArchivedCopies {...props} copy={{ url: WAYBACK, provider: "wayback", archived_at: "2026-06-01T12:00:00Z" }} />
    );
    expect(
      screen.getByRole("link", { name: "Wayback Machine copy of the source" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "archive.today copy of the source" })
    ).toBeNull();
    unmount();

    render(
      <ArchivedCopies {...props} copy={{ url: ARCHIVE_TODAY, provider: "archive_today", archived_at: "2026-06-01T12:00:00Z" }} />
    );
    expect(
      screen.getByRole("link", { name: "archive.today copy of the source" })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: "Wayback Machine copy of the source" })
    ).toBeNull();
  });

  // Two states and no third: this surface never writes.
  it("shows a missing copy as an inert grey mark, for every viewer alike", () => {
    render(<ArchivedCopies {...props} copy={null} />);
    // Shown, but inert.
    expect(
      screen.getByRole("button", { name: "No archived copy of the source" })
    ).toBeDisabled();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  // The row explains the mark, so no `?` beside it.
  it("carries no help affordance of its own", () => {
    render(<ArchivedCopies {...props} copy={{ url: WAYBACK, provider: "wayback", archived_at: "2026-06-01T12:00:00Z" }} />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });
});

/**
 * The paste field accepts every allowed host, not just the one page its link
 * opens.
 */
describe("the pasted snapshot, whichever service produced it", () => {
  const SOURCE = "https://t.me/channel/1";

  // One case per accepted host, read off the list the component checks, so a new
  // host cannot go untested.
  const CASES = SNAPSHOT_HOSTS.map(
    (host) =>
      [
        host,
        host === "web.archive.org"
          ? `https://${host}/web/20260601120000/${SOURCE}`
          : `https://${host}/abcde`,
      ] as const
  );

  it.each(CASES)("is accepted from %s", (_host, snapshot) => {
    expect(isSnapshotUrl(snapshot)).toBe(true);

    render(
      <ArchiveSnapshotField
        link={SOURCE}
        describes={"the source"}
        value={snapshot}
        onChange={() => {}}
      />
    );
    expect(screen.queryByText(SNAPSHOT_HINT)).toBeNull();
  });

  it("is refused when its host archives nothing", () => {
    expect(isSnapshotUrl("https://example.test/not-an-archive")).toBe(false);
    render(
      <ArchiveSnapshotField
        link={SOURCE}
        describes={"the source"}
        value="https://example.test/not-an-archive"
        onChange={() => {}}
      />
    );
    expect(screen.getByText(SNAPSHOT_HINT)).toBeInTheDocument();
  });

  // A snapshot replaying another link renders no inline banner while editing; forms confirm it on submit.
  it("accepts a snapshot that replays another link without rendering an inline warning banner", () => {
    const snapshot = "https://web.archive.org/web/20260601120000/https://elsewhere.test/x";
    expect(isSnapshotUrl(snapshot)).toBe(true);
    expect(snapshotMismatchForLink(SOURCE, snapshot)).toBe("https://elsewhere.test/x");

    render(
      <ArchiveSnapshotField
        link={SOURCE}
        describes={"the source"}
        value={snapshot}
        onChange={() => {}}
      />
    );

    expect(screen.queryByText("https://elsewhere.test/x")).toBeNull();
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();
    expect(screen.queryByText(SNAPSHOT_HINT)).toBeNull();
    expect(screen.getByRole("textbox")).toHaveValue(snapshot);
  });

  it("reports no mismatch when the snapshot replays the link it sits under or is invalid", () => {
    const matching = `https://web.archive.org/web/20260601120000/${SOURCE}`;
    expect(snapshotMismatchForLink(SOURCE, matching)).toBeNull();
    expect(snapshotMismatchForLink(SOURCE, "https://example.test/not-an-archive")).toBeNull();
    expect(snapshotMismatchForLink(SOURCE, "")).toBeNull();
  });

  it("collects mismatched snapshots across editable drafts while skipping read-only and untouched stored links", () => {
    const mismatchSnapshot = "https://web.archive.org/web/20260601120000/https://elsewhere.test/x";
    const editableDraft = {
      ...newSourceDraft(),
      title: "Bridge clip",
      links: [{ ...blankLink(), url: SOURCE, snapshotUrl: mismatchSnapshot }],
    };
    const foreignDraft = sourceDraftFrom(
      source({
        id: "s-foreign",
        owner: BOB,
        links: [
          {
            url: SOURCE,
            posted_at: null,
            posted_at_precision: "instant",
            archived: {
              url: mismatchSnapshot,
              provider: "wayback",
              archived_at: "2026-06-01T12:00:00Z",
            },
          },
        ],
      }),
    );
    const untouchedStored = sourceDraftFrom(
      source({
        id: "s-own",
        links: [
          {
            url: SOURCE,
            posted_at: null,
            posted_at_precision: "instant",
            archived: {
              url: mismatchSnapshot,
              provider: "wayback",
              archived_at: "2026-06-01T12:00:00Z",
            },
          },
        ],
      }),
    );

    expect(mismatchedArchiveSnapshots([editableDraft])).toEqual([
      {
        sourceLabel: null,
        linkUrl: SOURCE,
        replayedUrl: "https://elsewhere.test/x",
      },
    ]);

    const multi = mismatchedArchiveSnapshots([editableDraft, foreignDraft, untouchedStored], {
      currentUsername: "ana",
    });
    expect(multi).toEqual([
      {
        sourceLabel: "Source 1: Bridge clip",
        linkUrl: SOURCE,
        replayedUrl: "https://elsewhere.test/x",
      },
    ]);

    expect(snapshotMismatchHeading(1)).toBe("Archived snapshot looks like another link");
    expect(snapshotMismatchHeading(2)).toBe("2 archived snapshots look like other links");

    render(<SnapshotMismatchList mismatches={multi} />);
    expect(screen.getByText("Source 1: Bridge clip")).toBeInTheDocument();
    expect(screen.getByText("https://elsewhere.test/x")).toBeInTheDocument();
    expect(screen.getByText(SOURCE)).toBeInTheDocument();
  });
});
