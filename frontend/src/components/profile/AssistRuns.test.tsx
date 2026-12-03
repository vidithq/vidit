import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AssistRuns } from "./AssistRuns";
import type { AssistRunListItem } from "@/lib/assist";
import type { PublicProfile } from "@/lib/users";

function profileFixture(overrides: Partial<PublicProfile> = {}): PublicProfile {
  return {
    id: "p1",
    username: "ana",
    bio: null,
    avatar_url: null,
    external_links: {},
    created_at: "2026-01-01T00:00:00Z",
    organizations: [],
    followers_count: 0,
    following_count: 0,
    is_following: false,
    ...overrides,
  };
}

function runFixture(overrides: Partial<AssistRunListItem> = {}): AssistRunListItem {
  return {
    id: "550e8400-e29b-41d4-a716-446655440000",
    mode: "geolocate",
    status: "succeeded",
    outcome: "place",
    title: "Bridge convoy clip",
    source_kind: "link",
    source_url: "https://x.com/user/status/123",
    thumbnail_url: "https://cdn.example.com/assist/r1/thumb.jpg",
    author: { username: "ana", avatar_url: null },
    published_event_id: null,
    duration_s: 252,
    created_at: "2026-04-12T10:00:00Z",
    finished_at: "2026-04-12T10:04:12Z",
    ...overrides,
  };
}

describe("AssistRuns", () => {
  it("renders the profile heading, description, and run link to /assist/<id>", () => {
    render(<AssistRuns profile={profileFixture()} runs={[runFixture()]} />);

    expect(screen.getByRole("heading", { name: "Assist runs" })).toBeInTheDocument();
    expect(
      screen.getByText("ana's public geolocation and proof runs, newest first."),
    ).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Bridge convoy clip" });
    expect(link).toHaveAttribute("href", "/assist/550e8400-e29b-41d4-a716-446655440000");
    expect(screen.getByText("Place found")).toBeInTheDocument();
    expect(screen.getByText("Geolocate")).toBeInTheDocument();
    expect(screen.getByText("4m 12s")).toBeInTheDocument();
  });

  it("renders proof runs with Build proof label and fallback title", () => {
    render(
      <AssistRuns
        profile={profileFixture()}
        runs={[
          runFixture({
            id: "r2",
            mode: "prove",
            status: "running",
            outcome: null,
            title: null,
            source_url: null,
            thumbnail_url: null,
            duration_s: null,
          }),
        ]}
      />,
    );

    expect(screen.getByRole("link", { name: "Proof run" })).toHaveAttribute("href", "/assist/r2");
    expect(screen.getByText("Build proof")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
  });
});
