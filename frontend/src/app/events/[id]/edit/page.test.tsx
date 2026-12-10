import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { mediaItem } from "@/test/media";
import { navState, push } from "@/test/navigationStub";
import { CONFLICTS, tagRow } from "@/test/taxonomy";
// jsdom cannot mount the map canvas (WebGL); it and the proof editor (its own test) keep a marker.
vi.mock("@/components/map/Map", () => import("@/test/mapStub"));
vi.mock("@/components/editor/RichTextEditor", () => import("@/test/richTextEditorStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

// Signed in as the row's owner, except where a test signs in someone else to reach the refusal.
const { auth, OWNER, VISITOR } = vi.hoisted(() => {
  const OWNER = { id: "u1", username: "ana" };
  const VISITOR = { id: "u2", username: "bo" };
  return { auth: { user: OWNER }, OWNER, VISITOR };
});

vi.mock("@/hooks/useRequireAuth", () => ({
  useRequireAuth: () => ({ user: auth.user, loading: false }),
}));

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

vi.mock("@/contexts/DetectionsContext", () => ({
  useDetectionsCount: () => ({ count: 2, refresh: vi.fn() }),
}));

// Every read the surface makes, by path: the row, the review queue, the taxonomy.
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => ({
    data: path === null ? null : resource(path),
    error: null,
    refetch: () => {},
  }),
}));

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

vi.mock("@/lib/events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/events")>()),
  saveVersion: vi.fn(),
  closeEvent: vi.fn(),
  getEventClosePreview: vi.fn(),
}));

import { FORM_INVALID_LABEL } from "@/components/ui/form-styles";
import { closeEvent, getEventClosePreview, saveVersion } from "@/lib/events";
import { PUBLISH_CONFIRM } from "@/components/records/PublishActions";
import type { Source } from "@/lib/sources";
import type { EventDetail, Tag } from "@/types";

import EditEventPage from "./page";
import { BOB, eventDetail, source as urlSource, standaloneSourceItem } from "@/test/eventDetail";
import { pickOption } from "@/test/options";

const saveVersionMock = vi.mocked(saveVersion);
const closeMock = vi.mocked(closeEvent);
const closePreviewMock = vi.mocked(getEventClosePreview);

const TAGS: Tag[] = [tagRow({ id: "t-drone" })];

const DEPOT = { id: "s1", name: "Depot", kind: "depot" };
const BRAVO = { id: "s2", name: "Bravo", kind: "airbase", distance_m: 640 };

/** The link writes the form sent, in order. */
const linkWrites = () =>
  apiFetch.mock.calls.filter(([path]) => String(path).includes("/site-links"))
    .map(([path, options]) => [path, options?.method, options?.body]);

/** The row's one source: its footage, posted once, with a seconds-precise post time. */
const source = (over: Partial<Source> = {}): Source =>
  urlSource({
    capture_device: "drone",
    links: [
      {
        url: "https://t.me/channel/12345",
        posted_at: "2026-05-30T14:32:27Z",
        posted_at_precision: "instant",
        archived: null,
      },
    ],
    media: mediaItem({ storage_url: "/local-storage/evidence.jpg" }),
    ...over,
  });

function detectionFixture(overrides: Partial<EventDetail> = {}): EventDetail {
  return eventDetail("d1", "Strike near Bakhmut", {
    status: "draft",
    version_no: 0,
    origin: "x_bot",
    origin_url: "https://x.com/analyst/status/1",
    sources: [source({ capture_device: null })],
    proof: '<img src="https://cdn.test/p.jpg">',
    geolocated_at: null,
    ...overrides,
  });
}

/** A published geolocation the owner is correcting, with the picks a publication required. */
function publishedFixture(overrides: Partial<EventDetail> = {}): EventDetail {
  return detectionFixture({
    status: "geolocated",
    version_no: 1,
    geolocated_at: "2026-06-02T11:00:00Z",
    // Both carry seconds, which the form inputs lack: an untouched save must not post the truncation back.
    occurred_time: "14:32:27",
    sources: [source()],
    tags: TAGS,
    conflicts: CONFLICTS,
    ...overrides,
  });
}

/** The row `/events/d1` serves, set per test. */
let row: EventDetail;

/** The live links `/events/d1/site-links` serves, set per test. */
let siteLinks: unknown[] = [];

function resource(path: string) {
  if (path.endsWith("/geolocator-invites")) return [];
  if (path.endsWith("/site-links")) return siteLinks;
  if (path.startsWith("/sites/suggestions")) return [BRAVO];
  if (path.startsWith("/events/d1")) return row;
  if (path === "/conflicts") return CONFLICTS;
  return null;
}

/** Make the two picks a review makes: the conflict, and the capture device the import left empty. */
function fillTheFloor() {
  pickOption("Conflict", /Russian invasion of Ukraine/);
  pickOption(/capture device$/, "Drone");
}

/** Fill the floor, then publish (the first click arms, the second writes). */
async function publishDetection() {
  fillTheFloor();
  fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
  fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));
}

/** Open the byline's add popover and pick `username` by its exact name. */
function pickCoGeolocator(username: string) {
  const add = screen.getByRole("button", { name: "Invite a geolocator" });
  if (add.getAttribute("aria-expanded") !== "true") fireEvent.click(add);
  const popover = screen.getByRole("dialog", { name: "Invite a geolocator" });
  const field = within(popover).getByRole("combobox");
  fireEvent.change(field, { target: { value: username } });
  fireEvent.keyDown(field, { key: "Enter" });
}

/** True when `later` comes after `earlier` in document order. */
function follows(earlier: Element, later: Element): boolean {
  return !!(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
}

/** Publish a version: the first click opens the note panel on the button, whose publish writes. */
async function saveNewVersion(note?: string) {
  const rail = screen.getByRole("complementary", { name: "Actions" });
  fireEvent.click(within(rail).getByRole("button", { name: "Publish version 2" }));
  const panel = await screen.findByRole("dialog", { name: "Version note" });
  if (note !== undefined) {
    fireEvent.change(within(panel).getByRole("textbox", { name: "Version note" }), {
      target: { value: note },
    });
  }
  fireEvent.click(within(panel).getByRole("button", { name: "Publish version 2" }));
}

/** Close the row on screen: the red close button, then the reason dialog. */
async function closeRow(label: string, reason: string) {
  fireEvent.click(within(screen.getByRole("complementary", { name: "Actions" })).getByRole("button", { name: label }));
  const dialog = screen.getByRole("dialog", { name: label });
  const confirm = within(dialog).getByRole("button", { name: label });
  await waitFor(() => expect(confirm).not.toBeDisabled());
  fireEvent.change(within(dialog).getByLabelText(/Close reason/), {
    target: { value: reason },
  });
  fireEvent.click(confirm);
}

/** Close the draft on screen. */
function closeDetection(reason: string) {
  return closeRow("Close this draft", reason);
}

beforeEach(() => {
  siteLinks = [];
  navState.params = { id: "d1" };
  useAuth.mockReturnValue(signedInAs("ana", ANA));
  apiFetch.mockResolvedValue([]);
  saveVersionMock.mockResolvedValue(publishedFixture({ version_no: 2 }));
  closePreviewMock.mockResolvedValue({ unused_sources: [], kept_sources: [] });
  row = detectionFixture();
  auth.user = OWNER;
});

describe("the detection edit surface", () => {
  it("labels the provenance link of a draft as Origin", () => {
    row = detectionFixture();
    render(<EditEventPage />);

    expect(screen.getByText("Origin")).toBeInTheDocument();
  });

  it("renders the form under a bare title, with Publish and the close in the sticky actions", () => {
    render(<EditEventPage />);

    expect(
      screen.getByRole("heading", { name: "Publish draft" })
    ).toBeInTheDocument();
    // The sticky actions come before the fields; no Cancel, and no bare Close.
    const rail = screen.getByRole("complementary", { name: "Actions" });
    const submit = within(rail).getByRole("button", { name: "Publish geolocation" });
    expect(screen.queryByRole("link", { name: "Cancel" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
    expect(follows(submit, document.getElementById("event-edit-form")!)).toBe(true);

    // The close shows as itself, a red icon button after Publish.
    const close = within(rail).getByRole("button", { name: "Close this draft" });
    expect(follows(submit, close)).toBe(true);
  });

  it("closes the detection behind its reason panel", async () => {
    closeMock.mockResolvedValue(detectionFixture({ status: "closed" }));
    render(<EditEventPage />);

    await closeDetection("Not a strike.");
    // A disposed detection leaves for the drafts workspace.
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith("/profile/ana/drafts")
    );
  });

  it("carries no queue position or Skip", () => {
    render(<EditEventPage />);
    expect(screen.queryByText(/Detection \d+ of/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Skip" })).toBeNull();
  });

  it("counts on Publish what publishing still needs", () => {
    render(<EditEventPage />);

    const rail = screen.getByRole("complementary", { name: "Actions" });
    // The import left no conflict: Publish counts it, and not the title it holds.
    const publish = within(rail).getByRole("button", { name: "Publish geolocation" });
    expect(publish).toHaveAccessibleDescription(/^\d+ missing: .*Conflict/);
    expect(publish).not.toHaveAccessibleDescription(/Title/);
  });

  it("publishes through the versioned write, naming version 0, then returns to the queue list", async () => {
    render(<EditEventPage />);
    await publishDetection();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    const [id, input] = saveVersionMock.mock.calls[0];
    expect(id).toBe("d1");
    expect(input.version_no).toBe(0);
    expect(input.note).toBeUndefined();
    expect(input.geolocator_invites).toEqual([]);
    // Outside a review pass, the publish leaves for the queue list.
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith("/profile/ana/drafts")
    );
  });

  it("invites the co-geolocators picked in the byline with the publish", async () => {
    render(<EditEventPage />);
    pickCoGeolocator("dee");
    pickCoGeolocator("eve");
    // The picks join the byline, faded until the publish invites them, and one goes on a click.
    expect(screen.getByRole("img", { name: "dee, invited when you publish" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove eve" }));
    expect(screen.queryByRole("link", { name: /^eve/ })).toBeNull();

    await publishDetection();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].geolocator_invites).toEqual(["dee"]);
  });

  it("opens a click-time ConfirmDialog listing owner v0 draft sources and excludes foreign or v1 sources", async () => {
    row = detectionFixture({
      sources: [
        source({ id: "s-draft", title: "Drone clip", version_no: 0, is_draft: true }),
        source({ id: "s-v1", title: "Published clip", version_no: 1, is_draft: false }),
        source({ id: "s-foreign", title: "Bob draft", version_no: 0, is_draft: true, owner: BOB }),
      ],
    });
    render(<EditEventPage />);

    expect(
      screen.queryAllByRole("status").filter((el) => !el.className.includes("sr-only")),
    ).toEqual([]);
    expect(screen.queryByText(/also publishes/)).toBeNull();

    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish geolocation?" });
    expect(saveVersionMock).not.toHaveBeenCalled();
    expect(
      within(dialog).getByText(/Publishing this event also publishes 1 draft source to version 1/),
    ).toBeInTheDocument();
    const link = within(dialog).getByRole("link", { name: "Drone clip" });
    expect(link).toHaveAttribute("href", "/sources/s-draft");
    expect(within(dialog).queryByRole("link", { name: "Published clip" })).toBeNull();
    expect(within(dialog).queryByRole("link", { name: "Bob draft" })).toBeNull();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(saveVersionMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    const reopen = await screen.findByRole("dialog", { name: "Publish geolocation?" });
    fireEvent.click(within(reopen).getByRole("button", { name: "Publish" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana/drafts"));
  });

  it("shows attached owned v0 sources with citation pills in the click-time publish dialog", async () => {
    const pickerDraft = standaloneSourceItem({
      id: "s-picked",
      title: "Picked v0 clip",
      version_no: 0,
      is_draft: true,
      capture_device: "drone",
      event_citation_count: 2,
      case_citation_count: 1,
    });
    apiFetch.mockImplementation((path: string) => {
      if (path.startsWith("/sources?")) {
        return Promise.resolve({ items: [pickerDraft], total: 1 });
      }
      return Promise.resolve([]);
    });

    row = detectionFixture({
      sources: [source({ id: "s-v1", title: "Existing v1", version_no: 1, is_draft: false })],
    });
    render(<EditEventPage />);
    expect(screen.queryByText(/also publishes/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Attach existing" }));
    fireEvent.click(await screen.findByRole("option", { name: /Picked v0 clip/ }));
    expect(screen.queryByText(/also publishes/)).toBeNull();

    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish geolocation?" });
    expect(
      within(dialog).getByText(/Publishing this event also publishes 1 draft source to version 1/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Picked v0 clip" })).toHaveAttribute(
      "href",
      "/sources/s-picked",
    );
    expect(within(dialog).getByText("2 events · 1 case")).toBeInTheDocument();
  });

  it("includes draft sources inside PublishCitingEventsDialog when a draft publish also edits a shared owned source", async () => {
    apiFetch.mockImplementation((path: string) => {
      if (path === "/sources/s-v1") {
        return Promise.resolve({
          ...standaloneSourceItem({ id: "s-v1" }),
          can_edit: true,
          can_delete: false,
          cited_events: [],
          cited_cases: [],
          versions: [],
          next_version_no: 2,
          citing_events: [
            {
              id: "ev-2",
              title: "Convoy at bridge",
              coords: null,
              occurred_date: "2026-06-01",
              is_graphic: false,
              status: "geolocated" as const,
              before_closed_status: null,
              owner: ANA,
              geolocators: [],
              media: null,
              tags: [],
              conflicts: [],
              cited_version_no: 1,
              approval_count: 0,
            },
          ],
        });
      }
      return Promise.resolve([]);
    });

    row = detectionFixture({
      sources: [
        source({ id: "s-v1", title: "Shared clip", version_no: 1, is_draft: false }),
        source({ id: "s-draft", title: "Draft drone clip", version_no: 0, is_draft: true }),
      ],
    });
    render(<EditEventPage />);
    expect(screen.queryByText(/also publishes/)).toBeNull();

    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/999" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish to your other events too?" });
    expect(within(dialog).getByText("Convoy at bridge")).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Publishing this event also publishes 1 draft source to version 1/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Draft drone clip" })).toHaveAttribute(
      "href",
      "/sources/s-draft",
    );

    fireEvent.click(within(dialog).getByRole("button", { name: "Publish this event only" }));
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
  });

  it("replaces a local v0 draft source via the click-time match dialog and sends replaces_draft_source_id on publish", async () => {
    const bobSource = standaloneSourceItem({
      id: "s-bob-pub",
      title: "Bob verified footage",
      owner: BOB,
      capture_device: "drone",
      links: [
        {
          url: "https://t.me/channel/12345",
          posted_at: "2026-05-30T14:32:27Z",
          posted_at_precision: "instant",
          archived: null,
        },
      ],
      media: mediaItem({ id: "m-bob", storage_url: "/local-storage/bob.jpg" }),
    });
    apiFetch.mockImplementation((path: string) => {
      if (path === "/sources/probe") {
        return Promise.resolve({
          matches: [
            {
              id: bobSource.id,
              title: bobSource.title,
              owner: BOB,
              links: bobSource.links,
              capture_device: bobSource.capture_device,
              is_graphic: false,
              media: bobSource.media,
              is_draft: false,
              created_at: "2026-05-30T14:00:00Z",
              match_reason: "Same source URL",
              event_citation_count: 1,
              case_citation_count: 0,
            },
          ],
        });
      }
      if (path === `/sources/${bobSource.id}`) {
        return Promise.resolve({
          ...bobSource,
          can_edit: false,
          can_delete: false,
          cited_events: [],
          cited_cases: [],
          versions: [],
          next_version_no: 2,
          citing_events: [],
        });
      }
      return Promise.resolve([]);
    });

    row = detectionFixture({
      sources: [source({ id: "s-draft", title: "Local draft", version_no: 0, is_draft: true, capture_device: null })],
    });
    render(<EditEventPage />);

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        "/sources/probe",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(
      screen.queryAllByRole("status").filter((el) => !el.className.includes("sr-only")),
    ).toEqual([]);
    expect(screen.queryByText(/also publishes/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Cite this source" })).toBeNull();

    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", {
      name: "1 matching source from another analyst",
    });
    expect(saveVersionMock).not.toHaveBeenCalled();
    expect(within(dialog).getByText("Other analysts")).toBeInTheDocument();
    expect(
      within(dialog).getByRole("link", { name: "Bob verified footage" }),
    ).toHaveAttribute("href", "/sources/s-bob-pub");
    expect(
      within(dialog).getByText(/Publishing this event also publishes 1 draft source to version 1/),
    ).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cite this source" }));

    expect(await screen.findByText("Owned by bob (read-only)")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].sources).toEqual([
      expect.objectContaining({
        id: null,
        source_id: "s-bob-pub",
        replaces_draft_source_id: "s-draft",
        role: "direct",
      }),
    ]);
  });

  it("publishes anyway from the click-time match dialog without a second draft confirm", async () => {
    apiFetch.mockImplementation((path: string) => {
      if (path === "/sources/probe") {
        return Promise.resolve({
          matches: [
            {
              id: "s-bob-pub",
              title: "Bob verified footage",
              owner: BOB,
              links: [],
              capture_device: "drone",
              is_graphic: false,
              media: null,
              is_draft: false,
              created_at: "2026-05-30T14:00:00Z",
              match_reason: "Same source URL",
              event_citation_count: 1,
              case_citation_count: 0,
            },
          ],
        });
      }
      return Promise.resolve([]);
    });

    row = detectionFixture({
      sources: [source({ id: "s-draft", title: "Local draft", version_no: 0, is_draft: true })],
    });
    render(<EditEventPage />);

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        "/sources/probe",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", {
      name: "1 matching source from another analyst",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana/drafts"));
  });

  it("keeps the match dialog open for remaining matched slots after citing one slot", async () => {
    const bobFirst = standaloneSourceItem({
      id: "s-bob-1",
      title: "Bob first clip",
      owner: BOB,
      capture_device: "drone",
      links: [
        {
          url: "https://t.me/channel/111",
          posted_at: null,
          posted_at_precision: "instant",
          archived: null,
        },
      ],
      media: mediaItem({ id: "m-bob-1", storage_url: "/local-storage/bob1.jpg" }),
    });
    apiFetch.mockImplementation((path: string, init?: { body?: string }) => {
      if (path === "/sources/probe") {
        const body = JSON.parse((init?.body as string) ?? "{}");
        const urls: string[] = Array.isArray(body.urls) ? body.urls : [];
        if (urls.some((u) => u === "https://t.me/channel/111")) {
          return Promise.resolve({
            matches: [
              {
                id: bobFirst.id,
                title: bobFirst.title,
                owner: BOB,
                links: bobFirst.links,
                capture_device: "drone",
                is_graphic: false,
                media: bobFirst.media,
                is_draft: false,
                created_at: "2026-05-30T14:00:00Z",
                match_reason: "Same source URL",
                event_citation_count: 1,
                case_citation_count: 0,
              },
            ],
          });
        }
        if (urls.some((u) => u === "https://t.me/channel/222")) {
          return Promise.resolve({
            matches: [
              {
                id: "s-own-2",
                title: "My second clip",
                owner: ANA,
                links: [],
                capture_device: "drone",
                is_graphic: false,
                media: null,
                is_draft: false,
                created_at: "2026-05-30T14:00:00Z",
                match_reason: "Same source URL",
                event_citation_count: 2,
                case_citation_count: 0,
              },
            ],
          });
        }
        return Promise.resolve({ matches: [] });
      }
      if (path === `/sources/${bobFirst.id}`) {
        return Promise.resolve({
          ...bobFirst,
          can_edit: false,
          can_delete: false,
          cited_events: [],
          cited_cases: [],
          versions: [],
          next_version_no: 2,
          citing_events: [],
        });
      }
      return Promise.resolve([]);
    });

    row = detectionFixture({
      sources: [
        source({
          id: "s-draft-1",
          title: "First draft",
          version_no: 0,
          is_draft: true,
          links: [
            {
              url: "https://t.me/channel/111",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
        }),
        source({
          id: "s-draft-2",
          title: "Second draft",
          version_no: 0,
          is_draft: true,
          links: [
            {
              url: "https://t.me/channel/222",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
        }),
      ],
    });
    render(<EditEventPage />);

    await waitFor(() =>
      expect(
        apiFetch.mock.calls.filter(([path]) => path === "/sources/probe").length,
      ).toBe(2),
    );
    pickOption("Conflict", /Russian invasion of Ukraine/);
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", { name: "2 matching sources on Vidit" });
    const firstRegion = within(dialog).getByRole("region", { name: "Source 1: First draft" });
    expect(
      within(dialog).getByRole("region", { name: "Source 2: Second draft" }),
    ).toBeInTheDocument();

    fireEvent.click(within(firstRegion).getByRole("button", { name: "Cite this source" }));

    await waitFor(() =>
      expect(
        screen.getByRole("dialog", { name: "You already have 1 matching source" }),
      ).toBeInTheDocument(),
    );
    const updatedDialog = screen.getByRole("dialog", {
      name: "You already have 1 matching source",
    });
    expect(within(updatedDialog).queryByText("Bob first clip")).toBeNull();
    expect(within(updatedDialog).getByText("My second clip")).toBeInTheDocument();

    fireEvent.click(within(updatedDialog).getByRole("button", { name: "Publish anyway" }));
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].sources[0]).toMatchObject({
      source_id: "s-bob-1",
      replaces_draft_source_id: "s-draft-1",
    });
  });

});

describe("the publish gate", () => {
  it("flags the whole floor at once, in page order", () => {
    row = detectionFixture({ title: "", coords: null, proof: null });
    render(<EditEventPage />);

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    expect(screen.getByText(/^Fill in the required fields/)).toHaveTextContent(
      "Title, Proof, Coordinates, Conflict."
    );
  });
});

describe("the publish confirm", () => {
  it("arms the one button in place and writes on the second click", async () => {
    render(<EditEventPage />);
    fillTheFloor();
    const button = screen.getByRole("button", { name: "Publish geolocation" });

    fireEvent.click(button);
    expect(button).toHaveAccessibleName("Confirm");
    expect(screen.getByText(PUBLISH_CONFIRM)).toHaveAttribute("role", "status");
    expect(saveVersionMock).not.toHaveBeenCalled();

    fireEvent.click(button);
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
  });
});

describe("editing a published geolocation", () => {
  beforeEach(() => {
    row = publishedFixture();
  });

  it("opens the correction form instead of refusing the edit", () => {
    render(<EditEventPage />);

    // A published row reaches the form under its own title and action.
    expect(
      screen.getByRole("heading", { name: "Edit geolocation" })
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish version 2" })).toBeInTheDocument();
    // Neither detection verb belongs here: the row is not skippable, and its close is named for the row.
    expect(screen.queryByRole("button", { name: "Publish geolocation" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull();
  });

  it("holds the save and the close in the actions, the geolocators beside the byline", () => {
    render(<EditEventPage />);

    const rail = screen.getByRole("complementary", { name: "Actions" });
    const save = within(rail).getByRole("button", { name: "Publish version 2" });
    const close = within(rail).getByRole("button", { name: "Close this geolocation" });
    expect(follows(save, close)).toBe(true);
    // The note is asked for at save time, never in the page.
    expect(screen.queryByRole("textbox", { name: "Version note" })).toBeNull();
    // The title section: the page heading (visually hidden), the Title field in the event title's
    // place, which joins the form from outside it, then the byline and its add button.
    const pageTitle = screen.getByRole("heading", { level: 1, name: "Edit geolocation" });
    const add = screen.getByRole("button", { name: "Invite a geolocator" });
    const title = screen.getByRole("textbox", { name: /Title/ });
    expect(follows(pageTitle, title) && follows(title, add)).toBe(true);
    const form = document.getElementById("event-edit-form") as HTMLFormElement;
    expect(form.contains(title)).toBe(false);
    expect((title as HTMLInputElement).form).toBe(form);
    // The picker floats in a popover outside the edit form; nothing opens in the page.
    fireEvent.click(add);
    expect(add).toHaveAttribute("aria-expanded", "true");
    const popover = screen.getByRole("dialog", { name: "Invite a geolocator" });
    expect(form.contains(popover)).toBe(false);
    expect(screen.queryByRole("heading", { name: /^Geolocators/ })).toBeNull();
  });

  it("closes the geolocation behind its reason, then lands on the event", async () => {
    closeMock.mockResolvedValue(publishedFixture({ status: "closed" }));
    render(<EditEventPage />);

    await closeRow("Close this geolocation", "Wrong town.");
    await waitFor(() =>
      expect(closeMock).toHaveBeenCalledWith("d1", "Wrong town.", {
        deleteSourceIds: [],
      })
    );
    await waitFor(() => expect(push).toHaveBeenCalledWith("/events/d1"));
  });

  it("offers the sources for correction, seeded from the row", () => {
    render(<EditEventPage />);

    // The import often picks the wrong media, so every source stays editable after publication; the
    // filed version keeps the old ones.
    expect(screen.getByRole("textbox", { name: "Source 1 link 1" })).toHaveValue(
      "https://t.me/channel/12345"
    );
    expect(screen.getByRole("button", { name: "Remove media" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add a source" })).toBeInTheDocument();
  });

  it("saves on the click that made it, then lands on the event", async () => {
    render(<EditEventPage />);

    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Corrected title" },
    });
    // No arming step: the first click asks for the optional note, and its save writes.
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].version_no).toBe(1);
    // A published row invites through its Geolocators panel, never with the save.
    expect(saveVersionMock.mock.calls[0][1]).not.toHaveProperty("geolocator_invites");
    await waitFor(() => expect(push).toHaveBeenCalledWith("/events/d1"));
  });

  it("keeps the seconds of an untouched post time and event time", async () => {
    render(<EditEventPage />);

    // Untouched inputs must not post the truncation back: each goes back at the row's own precision.
    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Corrected title" },
    });
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));

    const [, input] = saveVersionMock.mock.calls[0];
    expect(input.sources[0].links[0].posted_at).toBe("2026-05-30T14:32:27Z");
    expect(input.occurred_time).toBe("14:32:27");
  });

  it("posts a post time the editor actually moved, as a version", async () => {
    render(<EditEventPage />);

    fireEvent.change(screen.getByLabelText(/^Posted date, source 1/), {
      target: { value: "2026-05-30" },
    });
    fireEvent.change(screen.getByLabelText(/^Posted time \(UTC\), source 1/), {
      target: { value: "15:00" },
    });
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));

    expect(saveVersionMock.mock.calls[0][1].sources[0].links[0]).toMatchObject({
      posted_at: "2026-05-30T15:00",
      posted_at_precision: "instant",
    });
  });

  it("posts day precision when only a posted date is left after clearing the time", async () => {
    render(<EditEventPage />);

    fireEvent.change(screen.getByLabelText(/^Posted time \(UTC\), source 1/), {
      target: { value: "" },
    });
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));

    expect(saveVersionMock.mock.calls[0][1].sources[0].links[0]).toMatchObject({
      posted_at: "2026-05-30T00:00:00Z",
      posted_at_precision: "day",
    });
  });

  it("posts the version note beside the whole source list", async () => {
    render(<EditEventPage />);

    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Corrected title" },
    });
    await saveNewVersion("Coordinates were off by a block.");
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));

    const [id, input] = saveVersionMock.mock.calls[0];
    expect(id).toBe("d1");
    expect(input.note).toBe("Coordinates were off by a block.");
    // An untouched source goes back with its id and its file, so it is kept, not re-filed.
    expect(input.sources).toEqual([
      expect.objectContaining({ id: "s1", media_id: "m1", capture_device: "drone" }),
    ]);
  });

  it("corrects a source URL as a version of its own", async () => {
    render(<EditEventPage />);

    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/999" },
    });
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));

    expect(saveVersionMock.mock.calls[0][1].sources[0].links[0].url).toBe(
      "https://t.me/channel/999"
    );
  });

  it("refuses a save that would change nothing, without a request", async () => {
    render(<EditEventPage />);

    // The form posts the whole editable state, so an untouched save would mint a version with no
    // changed fields: the first click refuses it before asking for a note.
    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));

    expect(
      await screen.findByText("Nothing changed since version 1.")
    ).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Version note" })).toBeNull();
    expect(saveVersionMock).not.toHaveBeenCalled();

    // A moved field makes it a correction again.
    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Corrected title" },
    });
    await saveNewVersion();
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
  });

  it("saves a change to the Linked sites alone with Publish changes, filing no version", async () => {
    siteLinks = [{ site: DEPOT, effect: "damage", linked_at: "2026-06-03T00:00:00Z" }];
    render(<EditEventPage />);

    expect(screen.getByRole("heading", { name: /^Linked sites/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove Depot" }));
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(linkWrites()).toEqual([["/events/d1/site-links/s1", "DELETE", undefined]]);
    expect(saveVersionMock).not.toHaveBeenCalled();
  });

  it("links a site near the event once its effect is picked", async () => {
    render(<EditEventPage />);

    fireEvent.click(screen.getByRole("button", { name: "Linked sites" }));
    fireEvent.click(await screen.findByRole("button", { name: /Bravo/ }));
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));
    expect(linkWrites()).toEqual([]);
    expect(screen.getByRole("heading", { name: /^Linked sites/ })).toHaveClass(FORM_INVALID_LABEL);

    pickOption("Effect at Bravo", "Destruction");
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() => expect(push).toHaveBeenCalled());
    expect(linkWrites()).toEqual([
      ["/events/d1/site-links", "POST", JSON.stringify({ site_id: "s2", effect: "destruction" })],
    ]);
    expect(saveVersionMock).not.toHaveBeenCalled();
  });

  it("saves from the note panel on Enter, and writes nothing on Escape", async () => {
    render(<EditEventPage />);
    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Corrected title" },
    });
    const save = within(screen.getByRole("complementary", { name: "Actions" })).getByRole("button", {
      name: "Publish version 2",
    });

    fireEvent.click(save);
    expect(save).toHaveAttribute("aria-expanded", "true");
    const note = within(screen.getByRole("dialog", { name: "Version note" })).getByRole("textbox", {
      name: "Version note",
    });
    expect(note).toHaveFocus();
    fireEvent.keyDown(note, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Version note" })).toBeNull();
    expect(save).toHaveFocus();
    expect(saveVersionMock).not.toHaveBeenCalled();

    fireEvent.click(save);
    const again = screen.getByRole("textbox", { name: "Version note" });
    fireEvent.change(again, { target: { value: "Typo." } });
    fireEvent.keyDown(again, { key: "Enter" });
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].note).toBe("Typo.");
  });

  it("flags the floor before it refuses an unchanged save", async () => {
    row = publishedFixture({ conflicts: [] });
    render(<EditEventPage />);

    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    expect(await screen.findByText(/^Fill in the required fields/)).toHaveTextContent("Conflict");
    expect(screen.queryByText("Nothing changed since version 1.")).toBeNull();
    expect(saveVersionMock).not.toHaveBeenCalled();
  });

  it("asks whether to publish to other citing events when editing a shared owned source, and handles both confirm and publish this event only", async () => {
    const citingEvent = (id: string, title: string) => ({
      id,
      title,
      coords: null,
      occurred_date: "2026-06-01",
      is_graphic: false,
      status: "geolocated" as const,
      before_closed_status: null,
      owner: ANA,
      geolocators: [],
      media: null,
      tags: [],
      conflicts: [],
      cited_version_no: 1,
      approval_count: 1,
    });
    apiFetch.mockImplementation((path: string) => {
      if (path === "/sources/s1") {
        return Promise.resolve({
          ...standaloneSourceItem({ id: "s1" }),
          can_edit: true,
          can_delete: false,
          cited_events: [],
          cited_cases: [],
          versions: [],
          next_version_no: 2,
          citing_events: [
            citingEvent("d1", "Strike near Bakhmut"),
            citingEvent("ev-2", "Convoy at bridge"),
            citingEvent("ev-3", "Depot fire"),
          ],
        });
      }
      return Promise.resolve([]);
    });

    const { unmount } = render(<EditEventPage />);

    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/999" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish to your other events too?" });
    expect(apiFetch).toHaveBeenCalledWith("/sources/s1");
    expect(within(dialog).queryByText("Strike near Bakhmut")).toBeNull();
    expect(within(dialog).getByText("Convoy at bridge")).toBeInTheDocument();
    expect(within(dialog).getByText("Depot fire")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("switch", { name: "Include Depot fire" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish with 1 other event" }));
    expect(within(dialog).getByText("Add a version note.")).toBeInTheDocument();
    expect(saveVersionMock).not.toHaveBeenCalled();

    fireEvent.change(within(dialog).getByLabelText("Version note"), {
      target: { value: "Fixed channel link" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish with 1 other event" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].note).toBe("Fixed channel link");
    expect(saveVersionMock.mock.calls[0][1].sources[0]).toMatchObject({
      id: "s1",
      publish_event_ids: ["ev-2"],
    });

    unmount();
    saveVersionMock.mockClear();
    render(<EditEventPage />);

    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/888" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));

    const onlyDialog = await screen.findByRole("dialog", {
      name: "Publish to your other events too?",
    });
    fireEvent.click(within(onlyDialog).getByRole("button", { name: "Publish this event only" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].sources[0]).not.toHaveProperty("publish_event_ids");
  });

  it("opens the click-time match dialog when editing a published event source link to match an existing source", async () => {
    apiFetch.mockImplementation((path: string) => {
      if (path === "/sources/probe") {
        return Promise.resolve({
          matches: [
            {
              id: "s-bob-pub",
              title: "Bob matching clip",
              owner: BOB,
              links: [],
              capture_device: "drone",
              is_graphic: false,
              media: null,
              is_draft: false,
              created_at: "2026-05-30T14:00:00Z",
              match_reason: "Same source URL",
              event_citation_count: 1,
              case_citation_count: 0,
            },
          ],
        });
      }
      return Promise.resolve([]);
    });

    render(<EditEventPage />);
    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/777" },
    });

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        "/sources/probe",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(screen.queryByRole("button", { name: "Cite this source" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    const dialog = await screen.findByRole("dialog", {
      name: "1 matching source from another analyst",
    });
    expect(saveVersionMock).not.toHaveBeenCalled();
    expect(within(dialog).getByText("Other analysts")).toBeInTheDocument();
    expect(within(dialog).getByRole("link", { name: "Bob matching clip" })).toHaveAttribute(
      "href",
      "/sources/s-bob-pub",
    );

    fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));
    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
  });

  it("confirms a mismatched archived snapshot in one dialog on Publish version with optional version note and no inline banner", async () => {
    render(<EditEventPage />);

    fireEvent.click(screen.getByRole("button", { name: "Archive source 1, t.me" }));
    fireEvent.change(screen.getByLabelText("Archived copy of source 1, t.me"), {
      target: {
        value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
      },
    });
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Archived snapshot looks like another link",
    });
    expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();
    expect(saveVersionMock).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    const reopen = await screen.findByRole("dialog", {
      name: "Archived snapshot looks like another link",
    });
    fireEvent.change(within(reopen).getByLabelText("Version note"), {
      target: { value: "Kept alternate mirror" },
    });
    fireEvent.click(within(reopen).getByRole("button", { name: "Publish anyway" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    expect(saveVersionMock.mock.calls[0][1].note).toBe("Kept alternate mirror");
  });

});

describe("a state with no owner edit", () => {
  it("says so instead of offering a form", () => {
    row = detectionFixture({ status: "closed", close_reason: "AI-generated." });
    render(<EditEventPage />);

    expect(screen.getByText(/no edit form/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Publish version 2" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Publish geolocation" })).toBeNull();
  });

  it("sends a visitor of someone else's detection to the event", () => {
    auth.user = VISITOR;
    render(<EditEventPage />);

    expect(screen.queryByRole("button", { name: "Publish geolocation" })).toBeNull();
    expect(screen.getByRole("link", { name: "View this event" })).toHaveAttribute(
      "href",
      "/events/d1"
    );
  });
});
