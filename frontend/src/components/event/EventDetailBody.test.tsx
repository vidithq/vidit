import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { eventPageSlots, eventPanelContent } from "./EventDetailBody";
import { EventLayout, type EventSlot } from "./EventLayout";
import { MapPanelBody } from "@/components/map/MapSidePanel";
import { displayUrlsFor } from "@/lib/mediaUrls";
import type { Source } from "@/lib/sources";
import { source } from "@/test/eventDetail";
import type { EventDetail } from "@/types";

// The body writes nothing, so who is looking changes none of it: the owner's view is asserted through the same render.
const OWNER_ID = "u1";
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: OWNER_ID } }),
}));

// The media gallery's alt text is the event title.
const TITLE = "Strike on ammunition depot";

const IMAGE = {
  id: "m1",
  role: "source" as const,
  storage_url: "/local-storage/evidence.jpg",
  kind: "image" as const,
  sha256: "0".repeat(64),
};

// The footage: a drone image posted twice, the first link archived.
const FOOTAGE: Source = source({
  id: "s1",
  title: "Drone footage of the strike",
  capture_device: "drone",
  captured_at: "2026-06-01T09:30:00Z",
  capture_position: { lat: 48.02, lng: 37.79 },
  links: [
    {
      url: "https://t.me/channel/12345",
      posted_at: "2026-06-01T10:05:00Z",
      posted_at_precision: "instant",
      archived: {
        url: "https://web.archive.org/web/2026/https://t.me/channel/12345",
        provider: "wayback",
        archived_at: "2026-06-02T00:00:00Z",
      },
    },
    { url: "https://www.youtube.com/watch?v=x", posted_at: null, posted_at_precision: "instant", archived: null },
  ],
  tags: [{ id: "t9", name: "armor" }],
  media: IMAGE,
});

// An article: context, a URL only.
const ARTICLE: Source = source({
  id: "s2",
  role: "context",
  capture_device: null,
  links: [{ url: "https://news.example/a", posted_at: null, posted_at_precision: "instant", archived: null }],
});

function geoFixture(overrides: Partial<EventDetail> = {}): EventDetail {
  return {
    id: "g1",
    title: TITLE,
    coords: { lat: 48.015883, lng: 37.802411 },
    occurred_date: "2026-06-01",
    occurred_time: null,
    is_graphic: false,
    status: "geolocated",
    version_no: 1,
    close_reason: null,
    before_closed_status: null,
    detected_from_url: null,
    detected_via: null,
    owner: {
      id: "u1",
      username: "ana",
    },
    tags: [],
    conflicts: [
      {
        id: "c1",
        name: "Russian invasion of Ukraine",
        wikidata_id: "Q110999040",
        start_year: 2022,
        end_year: null,
        is_ongoing: true,
        tier: "major",
      },
    ],
    sources: [FOOTAGE, ARTICLE],
    proof: "<p>Anchor points match the imagery.</p>",
    created_at: "2026-06-02T10:00:00Z",
    hidden_at: null,
    geolocated_at: "2026-06-03T10:00:00Z",
    closed_at: null,
    thumbnail: IMAGE,
    requested_by: {
      id: "u2",
      username: "poster",
    },
    geolocators: [],
    ...overrides,
  };
}

// The map panel's body under its heading.
function PanelBody({ geo }: { geo: EventDetail }) {
  return <MapPanelBody content={eventPanelContent(geo)} />;
}

// The event page's body, as `EventShell` lays it out.
function PageBody({ geo, location }: { geo: EventDetail; location?: EventSlot }) {
  return <EventLayout {...eventPageSlots(geo, location)} />;
}

const block = (n: number) => screen.getByRole("region", { name: `Source ${n}` });

describe("eventPanelContent", () => {
  it("panel: thumbnail media, section headings, no request/author rows", () => {
    render(<PanelBody geo={geoFixture()} />);
    const img = screen.getByRole("img", { name: TITLE });
    // Derive the expected URL from the component's helper, decoded to survive next/image's loader encoding.
    expect(decodeURIComponent(img.getAttribute("src") ?? "")).toContain(
      displayUrlsFor(IMAGE).thumbnail
    );
    expect(screen.queryByText("Author")).not.toBeInTheDocument();
    // The author's username must appear nowhere in the panel body (it lives in the panel header).
    expect(screen.queryByText("ana")).not.toBeInTheDocument();
    // The panel carries the same section headings as the page (denser).
    expect(screen.getByText("Sources")).toBeInTheDocument();
    expect(screen.getByText("Location")).toBeInTheDocument();
    expect(screen.getByText("Details")).toBeInTheDocument();
    expect(screen.getByText("48.015883, 37.802411")).toBeInTheDocument();
    // An ongoing conflict carries its years too.
    expect(screen.getByText("Russian invasion of Ukraine (2022-present)")).toBeInTheDocument();
    expect(screen.getByText("Anchor points match the imagery.")).toBeInTheDocument();
  });

  it("page: hero media and the requested-by row, no author row", () => {
    render(<PageBody geo={geoFixture()} />);
    const img = screen.getByRole("img", { name: TITLE });
    expect(decodeURIComponent(img.getAttribute("src") ?? "")).toContain(
      displayUrlsFor(IMAGE).hero
    );
    expect(screen.getByText("Requested by")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "poster" })).toHaveAttribute("href", "/profile/poster");
    // The page header carries the byline.
    expect(screen.queryByText("Author")).not.toBeInTheDocument();
  });

  it("renders one block per source, in the order served", () => {
    render(<PageBody geo={geoFixture()} />);
    const first = block(1);
    expect(within(first).getByText("Drone footage of the strike")).toBeInTheDocument();
    expect(within(first).getByText("Direct")).toBeInTheDocument();
    expect(within(first).getByText("Drone · photo")).toBeInTheDocument();
    expect(within(first).getByText("1 Jun 2026, 09:30 UTC")).toBeInTheDocument();
    expect(within(first).getByText("48.0200, 37.7900")).toBeInTheDocument();
    expect(within(first).getByText("armor")).toBeInTheDocument();
    // An untitled source has no Title row, and a context source without a file shows no file area.
    const second = block(2);
    expect(within(second).queryByText("Title")).toBeNull();
    expect(within(second).getByText("Context")).toBeInTheDocument();
    expect(within(second).queryByRole("img")).toBeNull();
    expect(within(second).queryByText("No file")).toBeNull();
  });

  it("reads each source's capture device, with its file's kind when it has one", () => {
    render(
      <PageBody
        geo={geoFixture({
          sources: [
            { ...FOOTAGE, capture_device: null },
            { ...ARTICLE, capture_device: "satellite" },
          ],
        })}
      />
    );
    expect(within(block(1)).getByText("Photo")).toBeInTheDocument();
    expect(within(block(2)).getByText("Satellite")).toBeInTheDocument();
  });

  it("lists each link with its post date and its archived copy, named by source and link", () => {
    render(<PageBody geo={geoFixture()} />);
    const first = block(1);
    expect(within(first).getByRole("link", { name: "t.me" })).toHaveAttribute(
      "href",
      "https://t.me/channel/12345"
    );
    expect(within(first).getByText("t.me · 1 Jun 2026, 10:05 UTC")).toBeInTheDocument();
    expect(
      within(first).getByRole("link", { name: "Wayback Machine copy of source 1, link 1, t.me" })
    ).toHaveAttribute("href", "https://web.archive.org/web/2026/https://t.me/channel/12345");
    // A link with no copy states it, inert, for every reader.
    expect(
      within(first).getByRole("button", { name: "No archived copy of source 1, link 2, youtube.com" })
    ).toBeDisabled();
    expect(
      within(block(2)).getByRole("button", { name: "No archived copy of source 2, news.example" })
    ).toBeDisabled();
  });

  it("gates only the flagged source's file", () => {
    const clip = {
      ...FOOTAGE,
      id: "s3",
      title: "Second angle",
      is_graphic: true,
      media: { ...IMAGE, id: "m2", storage_url: "/local-storage/other.jpg" },
    };
    render(<PageBody geo={geoFixture({ sources: [FOOTAGE, clip] })} />);
    expect(within(block(1)).queryByRole("button", { name: /Show graphic/ })).toBeNull();
    expect(
      within(block(2)).getByRole("button", { name: "Show graphic content (18 or older)" })
    ).toBeInTheDocument();
  });

  it("says so when the event has no source yet", () => {
    render(<PanelBody geo={geoFixture({ sources: [], proof: null })} />);
    expect(screen.getByText("No source yet")).toBeInTheDocument();
    expect(screen.getByText("No proof provided")).toBeInTheDocument();
  });

  it("renders video media in the shared player, not as an image", () => {
    const { container } = render(
      <PanelBody
        geo={geoFixture({
          sources: [
            { ...FOOTAGE, media: { ...IMAGE, id: "m2", storage_url: "/local-storage/clip.mp4", kind: "video" } },
          ],
        })}
      />
    );
    // A clip plays in `VideoPlayer`, so the tile is the player's controller, not a bare native element.
    expect(container.querySelector("media-controller")).not.toBeNull();
    expect(container.querySelector("video[controls]")).toBeNull();
  });

  it("orders the page as sources, proof, the location slot, then the details", () => {
    render(
      <PageBody
        geo={geoFixture()}
        location={{ content: <div data-testid="location-map">map goes here</div> }}
      />
    );
    const slot = screen.getByTestId("location-map");
    const media = screen.getByRole("img", { name: TITLE });
    const proof = screen.getByText("Anchor points match the imagery.");
    const details = screen.getByText("Details");
    // Position is the contract, not mere presence: it is also the stacking order on a narrow screen.
    const follows = (a: Node, b: Node) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING;
    expect(follows(media, proof)).toBeTruthy();
    expect(follows(proof, slot)).toBeTruthy();
    expect(follows(slot, details)).toBeTruthy();
  });

  it("lists the conflicts and the event's tags in their own rows", () => {
    render(
      // The footage source carries a Tags row of its own; the article source does not.
      <PageBody
        geo={geoFixture({ tags: [{ id: "t3", name: "night" }], sources: [ARTICLE] })}
      />
    );
    expect(screen.getByText("Conflict")).toBeInTheDocument();
    expect(screen.getByText("Tags")).toBeInTheDocument();
    expect(screen.getByText("night")).toBeInTheDocument();
  });

  it("geolocated geo shows the Geolocated status, not detected markers", () => {
    render(<PageBody geo={geoFixture()} />);
    expect(screen.getByText("Status")).toBeInTheDocument();
    expect(screen.getByText("Geolocated")).toBeInTheDocument();
    expect(screen.queryByText("Detected")).not.toBeInTheDocument();
    expect(screen.queryByText("Detected from")).not.toBeInTheDocument();
  });

  it("detected geo shows the badge, status row, and provenance link", () => {
    render(
      <PageBody
        geo={geoFixture({
          status: "detected",
          detected_from_url: "https://x.com/ana/status/123",
          // A detection is nobody's request: the two provenance stamps never share a row outside a fixture.
          requested_by: null,
        })}
      />
    );
    expect(screen.getByText("Status")).toBeInTheDocument();
    expect(screen.getByText("Detected")).toBeInTheDocument();
    expect(screen.getByText("Detected from")).toBeInTheDocument();
    // Detected from renders via SourceLabel: host display, full URL as href, like the Source row.
    expect(screen.getByRole("link", { name: "x.com" })).toHaveAttribute(
      "href",
      "https://x.com/ana/status/123"
    );
    expect(
      screen.getByRole("button", { name: "What does the status mean?" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Where was this read from?" })
    ).toBeInTheDocument();
  });

  it("page without a requested-by trace omits the row", () => {
    render(
      <PageBody
        geo={geoFixture({ requested_by: null })}
      />
    );
    expect(screen.queryByText("Requested by")).not.toBeInTheDocument();
  });

  it("shows the closer's reason on a closed row, beside the status badge", () => {
    render(
      <PageBody
        geo={geoFixture({
          status: "closed",
          before_closed_status: "requested",
          close_reason: "Duplicate of an existing request.",
          closed_at: "2026-06-05T12:00:00Z",
          coords: null,
        })}
      />
    );
    expect(screen.getByText("Reason")).toBeInTheDocument();
    expect(
      screen.getByText("Duplicate of an existing request.")
    ).toBeInTheDocument();
    expect(screen.getByText("5 Jun 2026")).toBeInTheDocument();
    // The badge is the state, the Reason is why: neither carries hover text, and the `status`
    // concept's `?` names every dismissal shape.
    for (const node of screen.getAllByText("Closed")) {
      expect(node.closest("[title]")).toBeNull();
    }
  });

  // A retraction is the one closed shape with a full published record behind it: the page must say
  // the claim was taken back.
  it("marks a retracted geolocation as closed, with the reason and the day", () => {
    render(
      <PageBody
        geo={geoFixture({
          status: "closed",
          before_closed_status: "geolocated",
          close_reason: "Wrong village: the footage is from Vovchansk.",
          closed_at: "2026-06-05T12:00:00Z",
        })}
      />
    );
    expect(screen.getByText("Reason")).toBeInTheDocument();
    expect(
      screen.getByText("Wrong village: the footage is from Vovchansk.")
    ).toBeInTheDocument();
    expect(screen.getByText("5 Jun 2026")).toBeInTheDocument();
    expect(screen.getAllByText("Closed").length).toBeGreaterThan(0);
  });

  it("omits the Reason row when a closed row has no reason", () => {
    render(
      <PageBody
        geo={geoFixture({
          status: "closed",
          before_closed_status: "detected",
          close_reason: null,
        })}
      />
    );
    expect(screen.queryByText("Reason")).not.toBeInTheDocument();
  });

  it("puts the event time on its own row, date-only in Event date", () => {
    render(
      <PageBody
        geo={geoFixture({ occurred_date: "2026-06-01", occurred_time: "14:30:00", sources: [ARTICLE] })}
      />
    );
    expect(screen.getByText("Event time")).toBeInTheDocument();
    expect(screen.getByText("14:30 UTC")).toBeInTheDocument();
    expect(screen.getByText("1 Jun 2026")).toBeInTheDocument();
  });

  it("surfaces a standalone event time even when the date is unknown", () => {
    // The relaxed request path: an approximate hour (sun position) with no day.
    render(
      <PageBody
        geo={geoFixture({ occurred_date: null, occurred_time: "14:30:00" })}
      />
    );
    expect(screen.getByText("Event time")).toBeInTheDocument();
    expect(screen.getByText("14:30 UTC")).toBeInTheDocument();
    // A null date reads as Unknown, not an empty cell.
    expect(screen.getByText("Event date").parentElement).toHaveTextContent("Unknown");
  });

  it("omits the Event time row when no time is set", () => {
    render(<PageBody geo={geoFixture({ occurred_time: null })} />);
    expect(screen.queryByText("Event time")).not.toBeInTheDocument();
  });

  it("a request opened from a post reads Requested from, not Detected from", () => {
    render(
      <PageBody
        geo={geoFixture({
          status: "requested",
          coords: null,
          geolocated_at: null,
          detected_from_url: "https://x.com/ana/status/123",
          detected_via: "bot",
        })}
      />
    );
    expect(screen.getByText("Requested from")).toBeInTheDocument();
    expect(screen.queryByText("Detected from")).not.toBeInTheDocument();
  });

  it("omits optional OSA rows when absent and displays them when populated", () => {
    const { rerender } = render(<PageBody geo={geoFixture()} />);
    expect(screen.queryByText("Times")).toBeNull();
    expect(screen.queryByText("Proof points")).toBeNull();
    expect(screen.queryByText("Topics")).toBeNull();
    expect(screen.queryByText("License")).toBeNull();
    expect(screen.queryByText("Origin")).toBeNull();

    rerender(
      <PageBody
        geo={geoFixture({
          times: [
            { id: "t1", role: "occurred", value: "2026-06-01", confidence: null, source_id: null },
            { id: "t2", role: "observed", value: "2026-06-01T11:30:00Z", confidence: "probable", source_id: "s1" },
          ],
          proof_points: [
            {
              id: "pp1",
              role: "landmark",
              label: "Water tower",
              lat: 48.017,
              lng: 37.805,
              confidence: "certain",
              source_id: null,
            },
          ],
          topics: ["Q110999040"],
          license: "CC-BY-4.0",
          origin: { tool: "azimut", url: "https://example.org/case/1" },
        })}
      />,
    );
    expect(screen.getByText("Times")).toBeInTheDocument();
    expect(screen.getByText("2026-06-01T11:30:00Z")).toBeInTheDocument();
    expect(screen.getByText("Probable")).toBeInTheDocument();
    expect(screen.getByText("Proof points")).toBeInTheDocument();
    expect(screen.getByText("Landmark")).toBeInTheDocument();
    expect(screen.getByText("Water tower")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Q110999040" })).toHaveAttribute(
      "href",
      "https://www.wikidata.org/wiki/Q110999040",
    );
    expect(screen.getByText("CC-BY-4.0")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "azimut" })).toHaveAttribute(
      "href",
      "https://example.org/case/1",
    );
  });

  it("shows location confidence, radius, and withdrawn notice in the map panel", () => {
    render(
      <PanelBody
        geo={geoFixture({
          location_confidence: "refuted",
          location_radius_m: 1200,
          withdrawn: { at: "2026-06-10T00:00:00Z", reason: "Superseded by newer imagery." },
        })}
      />,
    );
    expect(screen.getByText("Confidence")).toBeInTheDocument();
    expect(screen.getByText("Refuted")).toBeInTheDocument();
    expect(screen.getByText("±1.2 km")).toBeInTheDocument();
    expect(
      screen.getByText("Withdrawn on 10 Jun 2026: Superseded by newer imagery."),
    ).toBeInTheDocument();
  });

});
