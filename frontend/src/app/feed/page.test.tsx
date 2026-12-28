import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { components } from "@/lib/api-types";
import type { FeedItem } from "@/lib/feed";
import type { ReadableError } from "@/lib/errors";
import { navState, replace } from "@/test/navigationStub";
import { stubIntersectionObserver } from "@/test/observersStub";

type FeedEvent = components["schemas"]["FeedItemRead"];

vi.mock("next/navigation", () => import("@/test/navigationStub"));

// Mutable so a test can hold the page behind the auth gate while the first page arrives.
const auth = vi.hoisted(() => ({ loading: false }));
vi.mock("@/hooks/useRequireAuth", () => ({
  useRequireAuth: () => ({
    user: auth.loading ? null : { username: "ana" },
    loading: auth.loading,
  }),
}));

// The profile read answers the follow count once the following view comes back empty, and the
// taxonomy reads feed the filter panel.
const profile = vi.hoisted(() => ({ following_count: 0 }));
// The histogram answers each `/feed/dates` path with `dates.total(path)` rows, or loads.
const dates = vi.hoisted(() => ({ total: (_path: string): number => 0, loading: false }));
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => {
    if (path?.startsWith("/feed/dates")) {
      return dates.loading
        ? { data: null, error: null, loading: true, refetch: () => {} }
        : { data: histogram(path, dates.total(path)), error: null, loading: false, refetch: () => {} };
    }
    const data =
      path === "/tags"
        ? [{ id: "t1", name: "airstrike" }]
        : path === "/conflicts?used=true"
          ? [{ id: "c1", name: "Russo-Ukrainian war" }]
          : path
            ? profile
            : null;
    return { data, error: null, loading: false, refetch: () => {} };
  },
}));

// The walk is `useCursorList`'s; this page owns the path it builds and what it makes of the rows.
const walk = vi.hoisted(() => ({
  items: [] as FeedItem[],
  error: null as ReadableError | null,
  loading: false,
  loadingMore: false,
  hasMore: false,
  loadMore: () => {},
  reload: () => {},
  paths: [] as string[],
}));
vi.mock("@/hooks/useCursorList", () => ({
  useCursorList: (buildPath: (cursor: string | null) => string) => {
    walk.paths.push(buildPath(null));
    return walk;
  },
}));
const downloadEventsOsa = vi.fn();
vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  downloadEventsOsa: (format: unknown, params: unknown) => downloadEventsOsa(format, params),
}));

import FeedPage from "./page";
import { histogram, seedOpenFilterGroups, sheetButton } from "@/test/filters";

const ANA = { id: "u1", username: "ana", avatar_url: null };
const BOB = { id: "u2", username: "bob", avatar_url: null };

function item(extra: Partial<FeedEvent>): FeedEvent {
  return {
    type: "event",
    id: "e1",
    title: "Strike on a depot",
    coords: null,
    occurred_date: null,
    is_graphic: false,
    status: "geolocated",
    owner: ANA,
    geolocators: [],
    media: null,
    tags: [],
    conflicts: [],
    feed_at: "2026-06-01T10:00:00Z",
    ...extra,
  };
}

const RUN: components["schemas"]["FeedAssistRead"] = {
  type: "assist",
  is_graphic: false,
  id: "run1",
  author: BOB,
  title: "Verify the bridge",
  mode: "prove",
  has_unverified_location: false,
  status: "succeeded",
  outcome: "place",
  source_kind: "upload",
  source_media: [{ kind: "video", url: "/clip.mp4" }],
  proof_image_url: "/proof.jpg",
  created_at: "2026-06-02T10:00:00Z",
  feed_at: "2026-06-02T10:00:00Z",
};

const lastPath = () => walk.paths[walk.paths.length - 1];

beforeEach(seedOpenFilterGroups);

beforeEach(() => {
  walk.items = [];
  walk.error = null;
  walk.loading = false;
  walk.loadingMore = false;
  walk.hasMore = false;
  walk.loadMore = vi.fn();
  walk.paths = [];
  profile.following_count = 0;
  dates.total = () => 0;
  dates.loading = false;
  auth.loading = false;
});

function scrollToFoot(observers: ReturnType<typeof stubIntersectionObserver>) {
  const row = screen.getByRole("button", { name: "Show more" }).parentElement!;
  observers.trigger(row);
}


const rail = () => screen.getByRole("complementary", { name: "Filters" });

/** Picks an option of a dimension through its line in the rail. */
function pick(dimension: string, option: string | RegExp) {
  const field = within(rail()).queryByRole("combobox", { name: dimension });
  if (field) {
    fireEvent.focus(field);
    fireEvent.click(screen.getByRole("option", { name: option }));
    return;
  }
  fireEvent.click(within(rail()).getByRole("button", { name: dimension }));
  fireEvent.click(within(screen.getByRole("dialog", { name: dimension })).getByRole("button", { name: option }));
  fireEvent.keyDown(screen.getByRole("dialog", { name: dimension }), { key: "Escape" });
}

describe("FeedPage", () => {
  it("links a draft and a geolocation to their event pages, credited by owner", () => {
    walk.items = [
      item({ id: "d1", title: "Imported bridge", status: "draft", owner: BOB }),
      item({ id: "g1", title: "Strike on a depot", coords: { lat: 48.01, lng: 37.8 } }),
    ];
    render(<FeedPage />);

    expect(screen.getByRole("link", { name: "Imported bridge" })).toHaveAttribute(
      "href",
      "/events/d1",
    );
    expect(screen.getByRole("link", { name: "Strike on a depot" })).toHaveAttribute(
      "href",
      "/events/g1",
    );
    expect(screen.getByRole("link", { name: "bob" })).toHaveAttribute("href", "/profile/bob");
  });

  it("links an assist to the run with its author, mode and result, and previews its proof", () => {
    walk.items = [
      { ...RUN, source_media: [{ kind: "image", url: "/later.jpg", source_index: 1 }] },
      item({}),
    ];
    render(<FeedPage />);

    const [run] = screen.getAllByRole("article");
    expect(within(run).getByRole("link", { name: RUN.title! })).toHaveAttribute("href", "/assist/run1");
    expect(within(run).getByRole("link", { name: "bob" })).toHaveAttribute("href", "/profile/bob");
    expect(run).toHaveTextContent("Proof built");
    expect(run).toHaveTextContent("Build proof");
    expect(run).toHaveTextContent("2 Jun 2026");
    expect(run.querySelector("img")).toHaveAttribute("src", "/proof.jpg");
    expect(run.querySelector("img")).toHaveClass("object-contain");
    expect(run.querySelector("video")).toBeNull();
  });

  it("keeps a graphic assist preview behind the same gate as an event", () => {
    walk.items = [{ ...RUN, is_graphic: true }];
    render(<FeedPage />);
    expect(screen.getByRole("button", { name: /Show graphic content/ })).toBeInTheDocument();
  });

  it("keeps the first source clip ahead of later images, a thumbnail and the proof", () => {
    walk.items = [
      { ...RUN, source_media: [{ kind: "image", url: "/first.jpg" }] },
      {
        ...RUN,
        id: "run2",
        source_media: [{ kind: "video", url: "/clip.mp4" }, { kind: "image", url: "/later.jpg" }],
        thumbnail_url: "/thumb.jpg",
      },
    ];
    render(<FeedPage />);
    const [still, clip] = screen.getAllByRole("article");
    expect(still.querySelector("img")).toHaveAttribute("src", "/first.jpg");
    const video = clip.querySelector("video")!;
    expect(video).toHaveAttribute("src", "/clip.mp4#t=0.1");
    Object.defineProperty(video, "duration", { value: 0.6 });
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBeCloseTo(0.3);
    expect(video.paused).toBe(true);
  });

  it("restores assist-only filters, drops event fields and supports a mixed pick", () => {
    navState.search = "scope=all&type=assist&submitted_from=2026-05-01&tag=airstrike";
    walk.items = [RUN];
    render(<FeedPage />);
    expect(lastPath()).toBe("/feed?scope=all&type=assist&submitted_from=2026-05-01");
    expect(screen.queryByRole("button", { name: "Export" })).toBeNull();
    expect(within(rail()).queryByText("Event date")).toBeNull();
    expect(within(rail()).getByText("Added")).toBeInTheDocument();

    pick("Show", "Draft");
    expect(lastPath()).toBe(
      "/feed?scope=all&type=event&type=assist&status=draft&submitted_from=2026-05-01",
    );
    expect(screen.getByRole("button", { name: "Export" })).toBeInTheDocument();
    fireEvent.click(within(rail()).getByRole("button", { name: "Remove Assist runs" }));
    expect(lastPath()).toBe("/feed?scope=all&status=draft&submitted_from=2026-05-01");
  });

  it("starts with all activity and keeps Following in the URL only when selected", () => {
    walk.items = [item({})];
    render(<FeedPage />);
    const following = within(rail()).getByRole("switch", { name: "Following" });
    expect(lastPath()).toBe("/feed?scope=all");
    expect(following).not.toBeChecked();

    fireEvent.click(following);
    expect(lastPath()).toBe("/feed?scope=following");
    expect(following).toBeChecked();
    expect(replace).toHaveBeenLastCalledWith("/feed?scope=following", { scroll: false });

    fireEvent.click(following);
    expect(lastPath()).toBe("/feed?scope=all");
    expect(following).not.toBeChecked();
    expect(replace).toHaveBeenLastCalledWith("/feed", { scroll: false });
  });

  it("offers All to an analyst who follows nobody", () => {
    navState.search = "scope=following";
    render(<FeedPage />);

    expect(screen.getByText("You follow no analysts yet")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show all activity" }));
    expect(lastPath()).toBe("/feed?scope=all");
  });

  it("says nothing matched when the analysts followed have posted nothing", () => {
    navState.search = "scope=following";
    profile.following_count = 3;
    render(<FeedPage />);

    expect(screen.getByText("Nothing from analysts you follow yet")).toBeInTheDocument();
    expect(screen.queryByText("You follow no analysts yet")).toBeNull();
    expect(screen.getByRole("button", { name: "Show all activity" })).toBeInTheDocument();
  });

  it("loads the next page when the end of the list scrolls into view", () => {
    const observers = stubIntersectionObserver();
    walk.items = [item({})];
    walk.hasMore = true;
    render(<FeedPage />);

    expect(walk.loadMore).not.toHaveBeenCalled();
    scrollToFoot(observers);
    expect(walk.loadMore).toHaveBeenCalledTimes(1);
  });

  it("keeps scrolling when the first page lands before the auth gate opens", () => {
    // A fresh load: the walk answers while auth is still loading, so the foot row mounts a
    // render after the page already knew a next page exists.
    const observers = stubIntersectionObserver();
    walk.items = [item({})];
    walk.hasMore = true;
    auth.loading = true;
    const { rerender } = render(<FeedPage />);
    auth.loading = false;
    rerender(<FeedPage />);

    scrollToFoot(observers);
    expect(walk.loadMore).toHaveBeenCalledTimes(1);
  });

  it("keeps the cards when the next page fails, and retries on click only", () => {
    const observers = stubIntersectionObserver();
    walk.items = [item({ title: "Already loaded" })];
    walk.hasMore = true;
    walk.error = { title: "Vidit hit a problem", message: "Retry in a moment.", fields: {} };
    render(<FeedPage />);

    expect(screen.getByRole("link", { name: "Already loaded" })).toBeInTheDocument();
    expect(screen.getByText("Vidit hit a problem")).toBeInTheDocument();
    const retry = screen.getByRole("button", { name: "Retry" });
    expect(observers.watchers.has(retry.parentElement!)).toBe(false);

    fireEvent.click(retry);
    expect(walk.loadMore).toHaveBeenCalledTimes(1);
  });

  it("shows only the error when the first page fails", () => {
    walk.error = { title: "Vidit hit a problem", message: "Retry in a moment.", fields: {} };
    render(<FeedPage />);

    expect(screen.getByText("Vidit hit a problem")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("spins while the next page loads and marks the end of the feed", () => {
    walk.items = [item({})];
    walk.hasMore = true;
    walk.loadingMore = true;
    const { rerender } = render(<FeedPage />);
    expect(screen.getByRole("button", { name: "Loading…" })).toBeDisabled();
    expect(screen.queryByText("You have reached the end of the feed")).toBeNull();

    walk.hasMore = false;
    walk.loadingMore = false;
    rerender(<FeedPage />);
    expect(screen.queryByRole("button", { name: /Load/ })).toBeNull();
    expect(screen.getByText("You have reached the end of the feed")).toBeInTheDocument();
  });

  it("names when each card entered the feed, by kind", () => {
    walk.items = [
      item({ id: "g1", feed_at: "2026-10-03T09:00:00Z" }),
      item({ id: "d1", title: "Imported strike", status: "draft", feed_at: "2026-10-05T09:00:00Z" }),
    ];
    render(<FeedPage />);

    const [event, draft] = screen.getAllByRole("article");
    expect(event).toHaveTextContent("Published 3 Oct 2026");
    expect(draft).toHaveTextContent("Draft 5 Oct 2026");
  });

  it("links a draft to its event page and dates its entry", () => {
    walk.items = [
      item({ id: "d1", title: "Imported strike", status: "draft", feed_at: "2026-10-05T09:00:00Z" }),
    ];
    render(<FeedPage />);

    expect(screen.getByRole("link", { name: "Imported strike" })).toHaveAttribute(
      "href",
      "/events/d1",
    );
    expect(screen.getByText("Draft 5 Oct 2026")).toBeInTheDocument();
  });

  it("lists every kind with no Show pick, and narrows to the chosen statuses, Draft included", () => {
    walk.items = [item({})];
    render(<FeedPage />);
    expect(lastPath()).toBe("/feed?scope=all");

    pick("Show", "Draft");
    expect(lastPath()).toBe("/feed?scope=all&status=draft");
    expect(within(rail()).getByRole("button", { name: "Remove Draft" })).toBeInTheDocument();

    pick("Show", "Geolocated");
    expect(lastPath()).toBe("/feed?scope=all&status=draft&status=geolocated");

    fireEvent.click(within(rail()).getByRole("button", { name: "Remove Draft" }));
    expect(lastPath()).toBe("/feed?scope=all&status=geolocated");
  });

  it("narrows the walk from the rail with every dimension the feed serves", () => {
    walk.items = [item({})];
    render(<FeedPage />);

    pick("Show", "Geolocated");
    pick("Conflict", /^Russo-Ukrainian war/);
    pick("Tags", "airstrike");
    pick("Media", "Video");
    expect(lastPath()).toBe(
      "/feed?scope=all&status=geolocated&conflict=Russo-Ukrainian+war&tag=airstrike&media=video",
    );
    expect(replace).toHaveBeenLastCalledWith(
      "/feed?status=geolocated&conflict=Russo-Ukrainian+war&tag=airstrike&media=video",
      { scroll: false },
    );
  });

  it("reads its filters off the URL, the date windows included", () => {
    navState.search = "scope=all&status=draft&author=ana&occurred_date_from=2024-01-01";
    walk.items = [item({})];
    render(<FeedPage />);

    expect(lastPath()).toBe("/feed?scope=all&status=draft&author=ana&occurred_date_from=2024-01-01");
    expect(within(rail()).getByRole("switch", { name: "Following" })).not.toBeChecked();
    expect(within(rail()).getByRole("button", { name: "Remove ana" })).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it("counts the rows the filters match beside the Filters header and the phone button", () => {
    navState.search = "scope=following";
    const header = () => within(rail()).getByRole("button", { name: "Filters" });
    walk.items = [item({})];
    dates.total = (path) => (path.includes("scope=all") ? 284 : 1);
    const { rerender } = render(<FeedPage />);

    expect(header()).toHaveAccessibleDescription("1 result");
    expect(sheetButton()).toHaveAccessibleDescription("1 result");

    fireEvent.click(within(rail()).getByRole("switch", { name: "Following" }));
    expect(header()).toHaveAccessibleDescription("284 results");
    expect(sheetButton()).toHaveAccessibleDescription("284 results");
    expect(header()).toHaveAttribute("aria-busy", "false");

    // While the next count loads, the last one stays under the loading dot.
    dates.loading = true;
    rerender(<FeedPage />);
    expect(header()).toHaveAttribute("aria-busy", "true");
    expect(header()).toHaveAccessibleDescription("284 results");
  });

  it("applies each change in the sheet at once, Following included", () => {
    walk.items = [item({})];
    render(<FeedPage />);

    fireEvent.click(sheetButton());
    const sheet = screen.getByRole("dialog", { name: "Filters" });
    fireEvent.click(within(sheet).getByRole("switch", { name: "Following" }));
    expect(lastPath()).toBe("/feed?scope=following");
    fireEvent.click(within(sheet).getByRole("switch", { name: "Approved only" }));
    expect(lastPath()).toBe("/feed?scope=following&approved=true");

    fireEvent.click(within(sheet).getByRole("button", { name: "Clear all" }));
    expect(lastPath()).toBe("/feed?scope=all");
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog", { name: "Filters" })).toBeNull();
  });

  it("exports matching feed events with the active filters", async () => {
    downloadEventsOsa.mockResolvedValue("vidit-events.osa.zip");
    navState.search = "scope=all&tag=airstrike&author=ana";
    walk.items = [item({})];
    render(<FeedPage />);

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));

    expect(downloadEventsOsa).toHaveBeenCalledWith(
      "zip",
      expect.objectContaining({ tags: ["airstrike"], author: "ana" }),
    );
  });

  it("says nothing matched the filters instead of the follow prompts", () => {
    navState.search = "scope=following";
    profile.following_count = 0;
    render(<FeedPage />);
    pick("Show", "Geolocated");

    expect(screen.getByText("Nothing in the feed matches the filters.")).toBeInTheDocument();
    expect(screen.queryByText("You follow no analysts yet")).toBeNull();
  });
});
