import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EventDetail, EventSnapshot, EventVersion } from "@/types";
import { BOB, OWNER, eventDetail, eventVersion } from "@/test/eventDetail";
import { navState, notFound, replace } from "@/test/navigationStub";

// The map canvas needs WebGL, absent in jsdom.
vi.mock("@/components/map/Map", () => import("@/test/mapStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => ({
    data: path === null ? null : (resource(path) ?? null),
    error: null,
    loading: false,
    refetch: () => {},
  }),
}));

import EventVersionPage from "./page";

const EVENT = eventDetail("e1", "v3 title", { version_no: 3, owner: OWNER, proof: "" });

const snapshot = (title: string): EventSnapshot => ({
  title,
  coords: { lat: 49.5, lng: 30.2 },
  occurred_date: "2026-06-01",
  occurred_time: null,
  tags: [],
  conflicts: [],
  proof: "",
  proof_media: [],
});

const version = (
  versionNo: number,
  snap: EventSnapshot,
  extra: Partial<EventVersion> = {},
) => eventVersion(versionNo, snap, { edited_by: BOB, ...extra });

let rows: Record<number, EventVersion>;
let current: EventDetail;

function resource(path: string): unknown {
  if (path === "/events/e1") return current;
  const match = path.match(/^\/events\/e1\/versions\/([0-9]+)$/);
  return match ? rows[Number(match[1])] : null;
}

beforeEach(() => {
  navState.params = { id: "e1", version: "v2" };
  current = EVENT;
  rows = {
    1: version(1, snapshot("v1 title"), { note: "why v2 happened" }),
    2: version(2, snapshot("v2 title"), { note: "why v3 happened" }),
  };
});

describe("EventVersionPage", () => {
  it("renders the event as that version stood, under a banner naming it", () => {
    render(<EventVersionPage />);
    expect(screen.getByRole("heading", { name: "v2 title" })).toBeTruthy();
    expect(screen.getByText(/Version 2 of 3/)).toBeTruthy();
    // The edit that produced version 2, filed on version 1.
    expect(screen.getByText("bob")).toBeTruthy();
    expect(screen.getByText("View the current version").getAttribute("href")).toBe(
      "/events/e1"
    );
    // The snapshot's coordinates, not the live row's.
    expect(screen.getByText(/49\.5/)).toBeTruthy();
  });

  it("shows the version on screen as selected in the header's version selector", () => {
    render(<EventVersionPage />);
    // The pinned selector reads in the page's Actions landmark, like every surface's writes.
    expect(screen.getByRole("complementary", { name: "Actions" })).toContainElement(
      screen.getByRole("button", { name: "v2: choose a version" })
    );
    fireEvent.click(screen.getByRole("button", { name: "v2: choose a version" }));
    const current = screen.getByRole("menuitem", { name: "v2" });
    expect(current.getAttribute("aria-current")).toBe("page");
    expect(current.getAttribute("href")).toBe("/events/e1/v2");
    expect(screen.getByRole("menuitem", { name: "v3" }).getAttribute("href")).toBe("/events/e1");
  });

  it("says version 1 was published rather than edited", () => {
    navState.params = { id: "e1", version: "v1" };
    render(<EventVersionPage />);
    // Version 1 carries the record's own author.
    const banner = screen.getByText(/Version 1 of 3/);
    expect(banner.textContent).toContain("published by");
    expect(banner.textContent).toContain("ana");
  });

  it("names version 0 after the draft the event was published from", () => {
    current = { ...EVENT, version_zero: "detection" };
    rows[0] = version(0, snapshot("As imported"));
    navState.params = { id: "e1", version: "v0" };
    render(<EventVersionPage />);
    expect(screen.getByRole("heading", { name: "As imported" })).toBeTruthy();
    const banner = screen.getByText(/The draft this event was published from/);
    expect(banner.textContent).toContain("imported by");
    expect(banner.textContent).toContain("ana");
    // It reads as the draft it was, and the selector names it so.
    const statusRow = screen.getByText("Status").parentElement!;
    expect(statusRow.textContent).toContain("Draft");
    expect(screen.getByRole("button", { name: "Draft: choose a version" })).toBeTruthy();
  });

  it("credits version 0 of a request to its asker, as the history does, not to the owner", () => {
    current = { ...EVENT, version_zero: "request", requested_by: BOB };
    rows[0] = version(0, snapshot("As asked"));
    navState.params = { id: "e1", version: "v0" };
    render(<EventVersionPage />);
    const header = screen.getByRole("heading", { name: "As asked" }).closest("header")!;
    expect(header.textContent).toContain("bob");
    expect(header.textContent).not.toContain("ana");
  });

  it("serves a redacted version as its banner and a notice, with no content", () => {
    rows[2] = version(2, {}, { redacted: true });
    render(<EventVersionPage />);
    expect(screen.getByText(/Version 2 of 3/)).toBeTruthy();
    expect(screen.getByText(/redacted this version/)).toBeTruthy();
    expect(screen.queryByTestId("map")).toBeNull();
  });

  it("forwards the current version to the canonical page", () => {
    navState.params = { id: "e1", version: "v3" };
    render(<EventVersionPage />);
    expect(replace).toHaveBeenCalledWith("/events/e1");
    expect(screen.queryByText(/Version 3 of 3/)).toBeNull();
  });

  it("404s a version past the current one", () => {
    navState.params = { id: "e1", version: "v9" };
    expect(() => render(<EventVersionPage />)).toThrow("NEXT_NOT_FOUND");
    expect(notFound).toHaveBeenCalled();
  });

  it("404s a segment that names no version", () => {
    for (const bad of ["v0", "verify", "2"]) {
      navState.params = { id: "e1", version: bad };
      notFound.mockClear();
      expect(() => render(<EventVersionPage />)).toThrow("NEXT_NOT_FOUND");
      expect(notFound).toHaveBeenCalled();
    }
  });
});
