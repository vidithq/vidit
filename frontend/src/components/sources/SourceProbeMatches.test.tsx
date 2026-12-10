import { useEffect, useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getSourceMock = vi.hoisted(() => vi.fn());
const probeMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  getStandaloneSource: getSourceMock,
  probeStandaloneSource: probeMock,
}));

import {
  blankLink,
  citedMatchDraft,
  newSourceDraft,
  sourceCreatePayload,
  sourceDraftFrom,
  type SourceDraft,
  type SourceMatch,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import { BOB, OWNER, source, standaloneSourceItem } from "@/test/eventDetail";
import { EventSourceMatchesDialog, useEventSourcesProbe } from "./SourceProbeMatches";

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

const detailFor = (match: SourceMatch): StandaloneSourceDetail => ({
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

const withUrl = (url: string): SourceDraft => {
  const draft = newSourceDraft();
  return { ...draft, links: [{ ...blankLink(), url }] };
};

const seen: { current: SourceDraft[] } = { current: [] };

function ProbeHost({
  initial,
  currentUsername = OWNER.username,
}: {
  initial: SourceDraft[];
  currentUsername?: string | null;
}) {
  const [sources, setSources] = useState(initial);
  const [open, setOpen] = useState(false);
  const [published, setPublished] = useState(false);

  useEffect(() => {
    seen.current = sources;
  }, [sources]);

  const slotMatches = useEventSourcesProbe({
    enabled: true,
    sources,
    currentUsername,
  });

  if (open && slotMatches.length === 0) {
    setOpen(false);
  }

  return (
    <div>
      <button
        type="button"
        onClick={() => {
          if (slotMatches.length > 0) setOpen(true);
          else setPublished(true);
        }}
      >
        Publish
      </button>
      {published && <p>Published</p>}
      {open && slotMatches.length > 0 && (
        <EventSourceMatchesDialog
          slotMatches={slotMatches}
          totalSources={sources.length}
          currentUsername={currentUsername}
          onCiteSlot={(draftKey, detail) => {
            setSources((prev) =>
              prev.map((d) =>
                d.key === draftKey ? citedMatchDraft(d, detail, currentUsername) : d,
              ),
            );
          }}
          onConfirm={() => {
            setOpen(false);
            setPublished(true);
          }}
          onCancel={() => setOpen(false)}
        />
      )}
    </div>
  );
}

beforeEach(() => {
  probeMock.mockReset();
  getSourceMock.mockReset();
});

describe("useEventSourcesProbe and EventSourceMatchesDialog", () => {
  it("groups matches under Your sources and Other analysts in a click-time dialog and swaps a v0 draft on Cite this source", async () => {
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
    probeMock.mockImplementation((body: { urls: string[] }) =>
      Promise.resolve({
        matches: body.urls.some((u) => u === "https://t.me/channel/77") ? [ownMatch, bobMatch] : [],
      }),
    );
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

    render(<ProbeHost initial={[sourceDraftFrom(v0Draft), secondSlot]} />);

    await waitFor(() =>
      expect(probeMock).toHaveBeenCalledWith(
        {
          urls: ["https://t.me/channel/77"],
          upload_id: null,
          sha256: SHA,
          exclude_source_id: "s-v0",
        },
        expect.any(AbortSignal),
      ),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText("2 matching sources on Vidit")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    const dialog = screen.getByRole("dialog", { name: "2 matching sources on Vidit" });
    const slotRegion = within(dialog).getByRole("region", { name: "Source 1" });
    expect(within(slotRegion).getByText("Your sources")).toBeInTheDocument();
    expect(within(slotRegion).getByText("Other analysts")).toBeInTheDocument();
    expect(within(slotRegion).getByText(/bob/)).toBeInTheDocument();

    const citeButtons = within(slotRegion).getAllByRole("button", { name: "Cite this source" });
    fireEvent.click(citeButtons[1]);

    await waitFor(() => expect(seen.current[0].sourceId).toBe("m-bob"));
    expect(getSourceMock).toHaveBeenCalledWith("m-bob");
    expect(screen.queryByRole("dialog")).toBeNull();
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
  });

  it("does not mark a modified v1 source for draft cleanup when replaced via Cite this source", async () => {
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
    const modifiedV1: SourceDraft = {
      ...sourceDraftFrom(v1Source),
      links: [{ ...blankLink(), url: "https://t.me/channel/77" }],
    };

    render(<ProbeHost initial={[modifiedV1]} />);

    await waitFor(() => expect(probeMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    const dialog = screen.getByRole("dialog", { name: "1 matching source from another analyst" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cite this source" }));

    await waitFor(() => expect(seen.current[0].sourceId).toBe("m-bob"));
    expect(seen.current[0].replacesDraftSourceId).toBeUndefined();
    expect(sourceCreatePayload(seen.current[0])).not.toHaveProperty("replaces_draft_source_id");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("clears the dialog after citing an own source even when another analyst also matched", async () => {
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
      match_reason: "Same source URL",
    });
    probeMock.mockResolvedValue({ matches: [ownMatch, bobMatch] });
    getSourceMock.mockResolvedValue(detailFor(ownMatch));

    render(<ProbeHost initial={[withUrl("https://t.me/channel/77")]} />);

    await waitFor(() => expect(probeMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    const dialog = screen.getByRole("dialog", { name: "2 matching sources on Vidit" });
    fireEvent.click(within(dialog).getAllByRole("button", { name: "Cite this source" })[0]);

    await waitFor(() => expect(seen.current[0].sourceId).toBe("m-own"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("filters out sources already attached to another slot of the event and prints fetch errors inside the dialog", async () => {
    const attached = makeMatch({ id: "s-already", title: "Already here", owner: BOB });
    const fresh = makeMatch({ id: "m-fresh", title: "Fresh match", owner: BOB });
    probeMock.mockResolvedValue({ matches: [attached, fresh] });
    getSourceMock.mockRejectedValue(new Error("Could not load source"));

    const existingSlot = sourceDraftFrom(source({ id: "s-already", title: "Already here", owner: BOB }));
    const editableSlot = withUrl("https://t.me/channel/77");

    render(<ProbeHost initial={[editableSlot, existingSlot]} />);

    await waitFor(() => expect(probeMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Publish" }));

    const dialog = screen.getByRole("dialog", { name: "1 matching source from another analyst" });
    expect(within(dialog).queryByText("Already here")).toBeNull();
    expect(within(dialog).getByText("Fresh match")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cite this source" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Could not load source");
    expect(seen.current[0].sourceId).toBeUndefined();
  });

  it("skips probing untouched existing v1 sources", async () => {
    probeMock.mockResolvedValue({ matches: [makeMatch()] });
    const untouchedV1 = sourceDraftFrom(
      source({
        id: "s-v1",
        title: "Existing v1 clip",
        version_no: 1,
        is_draft: false,
        owner: OWNER,
      }),
    );

    render(<ProbeHost initial={[untouchedV1]} />);

    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    expect(screen.getByText("Published")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(probeMock).not.toHaveBeenCalled();
  });
});
