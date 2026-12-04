import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useAuth } from "@/test/authStub";
import { navState } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

// MapLibre touches `window` at module scope.
vi.mock("next/dynamic", () => ({
  default: () => function MapStub() {
    return <div data-testid="map" />;
  },
}));

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

const useDetectionsCount = vi.fn();
vi.mock("@/contexts/DetectionsContext", () => ({
  useDetectionsCount: () => useDetectionsCount(),
}));

const useAssistConfig = vi.fn();
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => useAssistConfig(),
}));

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

import { apiFetch, apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { ApiError } from "@/lib/api";
import type { AssistRunListItem } from "@/lib/assist";
import { readResponse } from "@/lib/errors";
import type { Case } from "@/lib/cases";
import type { OrganizationMembership } from "@/lib/organizations";
import type { PublicProfile, UserStats } from "@/lib/users";
import { signedInAs, signedOut } from "@/test/auth";
import { caseRow, eventRow } from "@/test/case";
import type { EventListItem, MapPoint } from "@/types";

import ProfilePage from "./page";

const PROFILE: PublicProfile = {
  id: "u1",
  username: "ana",
  bio: "Open-source imagery, mostly Sahel.",
  avatar_url: null,
  external_links: { x: "ana_osint", website: "https://ana.example" },
  followers_count: 4,
  following_count: 2,
  created_at: "2026-01-05T09:00:00Z",
  is_following: false,
  organizations: [],
};

const SUBMISSION = eventRow("e1", "Strike near Bakhmut", {
  occurred_date: "2026-06-01",
  coords: { lat: 48.5, lng: 37.8 },
});

const STATS: UserStats = {
  total_events: 3,
  geolocated_count: 2,
  detected_count: 1,
  media_count: 5,
  top_conflicts: [{ name: "Sahel", count: 3 }],
  capture_devices: [{ name: "drone", count: 2 }],
  source_hosts: [{ name: "t.me", count: 3 }],
  other_hosts_count: 0,
  no_source_count: 0,
  activity: Array.from({ length: 7 }, (_, i) => ({
    period: `2026-${String(i + 1).padStart(2, "0")}`,
    count: i,
  })),
};

// [id, lat, lng, occurred_date, added_date, detected]
const POINT: MapPoint = ["e1", 48.5, 37.8, "2026-06-01", "2026-06-02", 0];

const CASES: Case[] = [
  caseRow({
    event_count: 2,
    first_date: "2026-06-01",
    last_date: "2026-06-02",
    created_at: "2026-06-03T09:00:00Z",
  }),
];

const MEMBERSHIPS: OrganizationMembership[] = [
  {
    organization: { slug: "osw", name: "Open Source Watch", avatar_url: null },
    role: "manager",
    joined_at: "2026-06-03T09:00:00Z",
  },
  {
    organization: { slug: "sahel-desk", name: "Sahel Desk", avatar_url: null },
    role: "member",
    joined_at: "2026-07-01T09:00:00Z",
  },
];

/** The blocks a reader meets, each named by text only that block shows, pinned by document position. */
const BLOCKS: Record<string, string> = {
  "Recent submissions": "recent submissions",
  Cases: "cases",
  Insights: "insights",
  Coverage: "coverage",
  // Edit mode only: this eyebrow titles the inputs.
  "Linked accounts": "linked accounts",
  "1 draft to review": "detections queue",
};

/** The named blocks, in the order the document puts them. */
function blockOrder(container: HTMLElement): string[] {
  const seen: string[] = [];
  for (const el of container.querySelectorAll("*")) {
    // The element's own words, else every ancestor of a marker would match.
    const own = Array.from(el.childNodes)
      .filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent)
      .join("")
      .trim();
    const block = BLOCKS[own];
    if (block && !seen.includes(block)) seen.push(block);
  }
  return seen;
}

/** Answers each read the profile makes by its path, and every other path with the profile.
 *  `stats: null` reads as a failed stats read, which the profile hides. */
function mockReads({
  profile = PROFILE,
  stats = STATS,
  submissions = [SUBMISSION],
  points = [POINT],
  memberships = MEMBERSHIPS,
  cases = CASES,
  assistRuns = [],
}: {
  profile?: PublicProfile;
  submissions?: EventListItem[];
  points?: MapPoint[];
  memberships?: OrganizationMembership[];
  cases?: Case[];
  stats?: UserStats | null;
  assistRuns?: AssistRunListItem[];
} = {}) {
  useApiResource.mockImplementation((path: string | null) => ({
    data: path === "/users/ana/stats"
      ? stats
      : path?.startsWith("/events?") && path.includes("sort=occurred")
      ? submissions
      : path?.startsWith("/events/points")
        ? points
        : path?.startsWith("/users/ana/cases")
          ? cases
          : path?.startsWith("/assist/runs")
            ? assistRuns
            : { ...profile, organizations: memberships },
    error: null,
    loading: false,
    refetch: vi.fn(),
  }));
}

function mountProfile() {
  return render(<ProfilePage />);
}

beforeEach(() => {
  navState.params = { username: "ana" };
  navState.pathname = "/profile/ana";
  useAssistConfig.mockReturnValue({
    config: null,
    enabled: false,
    loading: false,
    refresh: vi.fn(),
  });
});

describe("public profile order", () => {
  beforeEach(() => {
    useDetectionsCount.mockReturnValue({ count: 0, refresh: vi.fn() });
    mockReads();
    useAuth.mockReturnValue(signedOut());
  });

  it("shows a visitor the work, then the explanation", async () => {
    const { container } = mountProfile();
    // Insights arrive from their own fetch; wait before reading the order.
    await screen.findByText("Insights");

    // Map and Insights sit together; the growing list reads last.
    expect(blockOrder(container)).toEqual([
      "coverage",
      "insights",
      // The analyst's grouping, between the Insights card and the list.
      "cases",
      "recent submissions",
    ]);
    // The links sit in the header's identity block here, so the section that titles
    // their inputs belongs to edit mode alone.
    expect(screen.queryByText("Linked accounts")).toBeNull();
  });

  it("puts where to reach the analyst in the identity block under the handle, above the work", async () => {
    const { container } = mountProfile();
    await screen.findByText("Insights");

    // Bare marks: the handle goes in the accessible name, since a brand mark names only the platform.
    const x = screen.getByRole("link", { name: "X / Twitter: @ana_osint" });
    expect(x).toHaveAttribute("href", "https://x.com/ana_osint");
    expect(x.textContent).toBe("");
    // The href is the pasted URL as `URL` normalises it; the name shows the domain, not the scheme.
    const site = screen.getByRole("link", { name: "Website: ana.example" });
    expect(site).toHaveAttribute("href", "https://ana.example/");

    // The row sits inside the identity block (`h1 + div`) below the metadata line, above the work.
    const identity = container.querySelector("h1 + div")!;
    expect(identity).toContainElement(x);
    expect(identity).toContainElement(site);
    expect(
      screen.getByText("4 followers").compareDocumentPosition(x) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      x.compareDocumentPosition(screen.getByText("Coverage")) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it("gives a visitor Follow then Share and no edit or sign-out control", async () => {
    mountProfile();
    await screen.findByText("Insights");

    const follow = screen.getByRole("button", { name: "Follow" });
    const share = screen.getByRole("button", { name: "Copy link" });
    expect(follow).toBeInTheDocument();
    expect(share).toBeInTheDocument();
    expect(
      follow.compareDocumentPosition(share) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("keeps the owner's email off their own profile", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    mountProfile();
    await screen.findByText("Insights");

    // Account information lives on the settings page, not on a page anyone can open.
    expect(screen.queryByText("ana@example.test")).toBeNull();
  });

  it("titles the Insights charts", async () => {
    mountProfile();
    await screen.findByText("Insights");

    expect(screen.getByText("Event dates")).toBeInTheDocument();
    expect(screen.getByText("Source origin")).toBeInTheDocument();
  });

  it("moves the follower count with Follow and Unfollow before the answer lands", async () => {
    useAuth.mockReturnValue(signedInAs("bob"));
    let answer: () => void = () => {};
    apiFetch.mockImplementation(
      () => new Promise<void>((resolve) => (answer = resolve)),
    );
    mountProfile();
    await screen.findByText("Insights");
    expect(screen.getByText("4 followers")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Follow" }));
    expect(screen.getByText("5 followers")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/users/ana/follow", { method: "POST" });
    await act(async () => answer());
    expect(screen.getByText("5 followers")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Following" }));
    expect(screen.getByText("4 followers")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenLastCalledWith("/users/ana/follow", { method: "DELETE" });
    await act(async () => answer());
    expect(screen.getByText("4 followers")).toBeInTheDocument();
  });

  it("puts the follower count back when Follow fails", async () => {
    useAuth.mockReturnValue(signedInAs("bob"));
    apiFetch.mockRejectedValue(new ApiError("Server error", 500));
    vi.spyOn(console, "error").mockImplementation(() => {});
    mountProfile();
    await screen.findByText("Insights");

    fireEvent.click(screen.getByRole("button", { name: "Follow" }));

    expect(await screen.findByText("Couldn't follow, try again")).toBeInTheDocument();
    expect(screen.getByText("4 followers")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument();
  });

  it("keeps the owner's queue above the work", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    useDetectionsCount.mockReturnValue({ count: 1, refresh: vi.fn() });

    const { container } = mountProfile();
    await screen.findByText("Insights");

    // Pending work outranks the portfolio.
    expect(blockOrder(container)).toEqual([
      "detections queue",
      "coverage",
      "insights",
      "cases",
      "recent submissions",
    ]);
  });

  it("puts Edit, Share, and Sign out in the owner's header row without New case", async () => {
    const logout = vi.fn();
    useAuth.mockReturnValue({ ...signedInAs("ana", { id: "u1" }), logout });
    mountProfile();
    await screen.findByText("Insights");

    const edit = screen.getByRole("button", { name: "Edit" });
    const row = edit.parentElement!;
    expect(
      [...row.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual([
      "Edit",
      "Copy link",
      "Sign out",
    ]);
    expect(within(row).queryByRole("link", { name: "New case" })).toBeNull();

    // The first click arms, the second signs out.
    fireEvent.click(within(row).getByRole("button", { name: "Sign out" }));
    expect(logout).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole("button", { name: "Confirm sign out" }));
    expect(logout).toHaveBeenCalledOnce();
  });

  it("gives a visitor Share without Edit or Sign out", async () => {
    mountProfile();
    await screen.findByText("Insights");

    expect(screen.getByRole("button", { name: "Copy link" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "New case" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });

  it("skips fetching assist runs and hides the section when assist is disabled", async () => {
    useApiResource.mockClear();
    mountProfile();
    await screen.findByText("Insights");

    const paths = useApiResource.mock.calls.map(([path]) => path);
    expect(paths).not.toContain("/assist/runs?author=ana&limit=5");
    expect(paths).toContain(null);
    expect(screen.queryByRole("heading", { name: "Assist runs" })).toBeNull();
  });

  it("fetches and renders assist runs when assist is enabled for the viewer", async () => {
    useAssistConfig.mockReturnValue({
      config: { enabled: true, modes: ["geolocate", "prove"], quota: null },
      enabled: true,
      loading: false,
      refresh: vi.fn(),
    });
    mockReads({
      assistRuns: [
        {
          id: "550e8400-e29b-41d4-a716-446655440000",
          mode: "geolocate",
          status: "succeeded",
          outcome: "place",
          title: "Bridge convoy clip",
          source_kind: "link",
          source_url: "https://x.com/user/status/123",
          thumbnail_url: null,
          author: { username: "ana", avatar_url: null },
          published_event_id: null,
          duration_s: 120,
          created_at: "2026-04-12T10:00:00Z",
          finished_at: "2026-04-12T10:02:00Z",
        },
      ],
    });

    mountProfile();
    await screen.findByText("Insights");

    const paths = useApiResource.mock.calls.map(([path]) => path);
    expect(paths).toContain("/assist/runs?author=ana&limit=5");
    expect(screen.getByRole("heading", { name: "Assist runs" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Bridge convoy clip" })).toBeInTheDocument();
  });
});

describe("public profile identity", () => {
  beforeEach(() => {
    useDetectionsCount.mockReturnValue({ count: 0, refresh: vi.fn() });
    useAuth.mockReturnValue(signedOut());
  });

  function withProfile(
    overrides: Partial<PublicProfile>,
    memberships: OrganizationMembership[] = MEMBERSHIPS,
  ) {
    mockReads({
      profile: { ...PROFILE, ...overrides },
      submissions: [],
      points: [],
      memberships,
      cases: [],
      stats: null,
    });
  }

  it("reads the bio beside the handle rather than in a section of its own", () => {
    withProfile({});
    mountProfile();

    expect(screen.getByText("Open-source imagery, mostly Sahel.")).toBeInTheDocument();
    // A section eyebrow would put the bio back as a block and push the evidence below the fold.
    expect(screen.queryByText("Bio")).not.toBeInTheDocument();
  });

  it("leaves the metadata line under the handle when the analyst wrote no bio", () => {
    withProfile({ bio: null }, []);
    const { container } = mountProfile();

    // No empty line or orphaned card: the identity line sits under the handle.
    expect(container.querySelector("h1 + div")?.textContent).toBe(
      "4 followers·2 following·Member since 5 Jan 2026"
    );
    expect(screen.getByText("ana")).toBeInTheDocument();
  });

  it("shows the analyst's organizations as logos on the identity line, each linking to its page", () => {
    withProfile({ bio: null });
    const { container } = mountProfile();

    const identity = container.querySelector<HTMLElement>("h1 + div")!;
    const manager = within(identity).getByRole("link", {
      name: "Org manager of Open Source Watch",
    });
    expect(manager).toHaveAttribute("href", "/organizations/osw");
    expect(
      within(identity).getByRole("link", { name: "Member of Sahel Desk" }),
    ).toHaveAttribute("href", "/organizations/sahel-desk");

    fireEvent.pointerEnter(manager, { pointerType: "mouse" });
    expect(
      [...document.body.querySelectorAll('[aria-hidden="true"]')].some(
        (el) => el.textContent === "Org manager of Open Source Watch",
      ),
    ).toBe(true);

    // The logos replace the card: no section titled Organizations.
    expect(screen.queryByText("Organizations")).toBeNull();
  });

  it("shows no organization logos when the analyst belongs to none", () => {
    withProfile({}, []);
    mountProfile();

    expect(screen.queryByRole("list", { name: "Organizations" })).toBeNull();
    expect(screen.queryByRole("link", { name: /of / })).toBeNull();
  });

  it("copies the Discord username rather than linking it", () => {
    withProfile({ external_links: { discord: "mpgeoint" } });
    mountProfile();

    // Discord has no profile URL for a username, so the reader can only copy it.
    expect(
      screen.getByRole("button", { name: "Copy Discord username: mpgeoint" })
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Discord/ })).toBeNull();
  });

  it("renders no links line for a profile that carries no reachable link", () => {
    withProfile({ external_links: { website: "ftp://invalid.example" } });
    const { container } = mountProfile();

    // Nothing at all rather than an empty wrapper div: the identity stack holds only bio and metadata.
    expect(screen.queryByRole("link", { name: /X \/ Twitter/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Website/ })).toBeNull();
    expect(container.querySelector("h1 + div > div")?.children).toHaveLength(2);
  });

  it("prints the analyst's zeros in the identity line rather than hiding them", () => {
    withProfile({ followers_count: 0, following_count: 0 });
    mountProfile();

    // A profile that hides its zeros is one whose numbers cannot be read.
    expect(screen.getByText("0 followers")).toBeInTheDocument();
    expect(screen.getByText("0 following")).toBeInTheDocument();
    expect(screen.getByText("Member since 5 Jan 2026")).toBeInTheDocument();
  });

  it("opens the connections dialog on the clicked count's tab", async () => {
    withProfile({});
    apiFetchPage.mockResolvedValue({
      items: [{ id: "u2", username: "bob", avatar_url: null }],
      nextCursor: null,
    });
    mountProfile();

    fireEvent.click(screen.getByRole("button", { name: "4 followers" }));
    const dialog = screen.getByRole("dialog", { name: "ana connections" });
    expect(within(dialog).getByRole("button", { name: "Followers" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(await within(dialog).findByRole("link", { name: "bob" })).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog", { name: "ana connections" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "2 following" }));
    const reopened = screen.getByRole("dialog", { name: "ana connections" });
    expect(within(reopened).getByRole("button", { name: "Following" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await within(reopened).findByRole("link", { name: "bob" });
  });

  it("links every URL in the bio and leaves the sentence around it as text", () => {
    withProfile({ bio: "Threads on https://x.com/ana, notes at https://notes.example/ana." });
    mountProfile();

    expect(screen.getByRole("link", { name: "https://x.com/ana" })).toHaveAttribute(
      "href",
      "https://x.com/ana",
    );
    // An unknown host still links, through the confirmation.
    expect(screen.getByRole("link", { name: "https://notes.example/ana" })).toHaveAttribute(
      "aria-haspopup",
      "dialog",
    );
    expect(screen.getByText(/notes at/).textContent).toBe(
      "Threads on https://x.com/ana, notes at https://notes.example/ana.",
    );
  });
});

describe("public profile edit mode", () => {
  beforeEach(() => {
    useDetectionsCount.mockReturnValue({ count: 1, refresh: vi.fn() });
    mockReads();
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
  });

  it("collapses the page to the fields: the bio, then the linked-account inputs", async () => {
    const { container } = mountProfile();
    await screen.findByText("Insights");

    screen.getByRole("button", { name: "Edit" }).click();

    await waitFor(() =>
      expect(screen.getByText("Profile picture")).toBeInTheDocument()
    );
    // The read-only portfolio drops out; the links inputs are the one section left.
    expect(blockOrder(container)).toEqual(["linked accounts"]);
    // The two field groups stay contiguous and in reading order.
    expect(
      screen
        .getByText("Bio")
        .compareDocumentPosition(screen.getByText("Linked accounts")) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    // One place to read a linked account per mode: buttons give way to inputs.
    expect(screen.queryByRole("link", { name: /X \/ Twitter/ })).toBeNull();
    expect(screen.getByLabelText("X / Twitter")).toHaveValue(PROFILE.external_links.x);
    // Cancel and Save are the page's sticky actions, in place of the header cluster.
    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(within(actions).getByRole("button", { name: "Save" })).toBeInTheDocument();
    expect(within(actions).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    // The saved bio is not printed under the handle: the identity block drops out.
    expect(container.querySelector("h1 + div")).toBeNull();
  });

  it("shows the avatar once in edit mode, in the picker", async () => {
    useApiResource.mockImplementation((path: string | null) =>
      path === "/users/ana"
        ? {
            data: { ...PROFILE, avatar_url: "https://cdn.example/a.png" },
            error: null,
            loading: false,
            refetch: vi.fn(),
          }
        : {
            data: path === "/users/ana/stats" ? STATS : null,
            error: null,
            loading: false,
            refetch: vi.fn(),
          },
    );
    const { container } = mountProfile();
    await screen.findByText("Insights");
    expect(container.querySelectorAll("img")).toHaveLength(1);

    screen.getByRole("button", { name: "Edit" }).click();
    await screen.findByText("Profile picture");

    expect(container.querySelectorAll("img")).toHaveLength(1);
    expect(container.querySelector("h1 img")).toBeNull();
  });

  it("explains a refused website under the Website field", async () => {
    apiFetch.mockRejectedValue(
      new ApiError(
        "Unprocessable",
        422,
        null,
        false,
        readResponse(
          422,
          {
            detail: [
              {
                loc: ["body", "external_links", "website"],
                msg: "Value error, Not an http or https link",
                type: "value_error",
              },
            ],
          },
          null,
        ).error,
      ),
    );
    mountProfile();
    await screen.findByText("Insights");
    screen.getByRole("button", { name: "Edit" }).click();
    const website = await screen.findByLabelText("Website");

    fireEvent.change(website, { target: { value: "not a url" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("Not an http or https link.");
    expect(website).toHaveAccessibleDescription("Not an http or https link.");
  });
});
