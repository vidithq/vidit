import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ProfileInsights } from "./ProfileInsights";
import type { UserStats } from "@/lib/users";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

function statsFixture(overrides: Partial<UserStats> = {}): UserStats {
  return {
    geolocated_count: 12,
    detected_count: 3,
    total_events: 15,
    media_count: 20,
    top_conflicts: [{ name: "Russo-Ukrainian War", count: 9 }],
    capture_devices: [{ name: "drone", count: 5 }],
    source_hosts: [{ name: "t.me", count: 10 }],
    other_hosts_count: 0,
    no_source_count: 5,
    activity: [{ period: "2026-01", count: 15 }],
    ...overrides,
  };
}

/** Render the card and wait for the stats fetch to settle. */
async function renderCard(stats: UserStats) {
  apiFetch.mockResolvedValue(stats);
  render(<ProfileInsights username="ana" />);
  return screen.findByText("Insights");
}

describe("ProfileInsights", () => {
  it("opens the rows behind every tile, scoped to the analyst", async () => {
    await renderCard(statsFixture());

    // Each tile links into the set it was summed off: the status pair carries the lifecycle
    // vocabulary, the leaders their own name.
    expect(screen.getByRole("link", { name: /Geolocated/ })).toHaveAttribute(
      "href",
      "/search?type=event&status=geolocated&author=ana"
    );
    expect(screen.getByRole("link", { name: /Detected/ })).toHaveAttribute(
      "href",
      "/search?type=event&status=detected&author=ana"
    );
    expect(screen.getByRole("link", { name: /Top conflict/ })).toHaveAttribute(
      "href",
      "/search?type=event&conflict=Russo-Ukrainian+War&author=ana"
    );
    expect(
      screen.getByRole("link", { name: /Top capture device/ })
    ).toHaveAttribute("href", "/search?type=event&capture_device=drone&author=ana");
  });

  it("names the leader of each ranked list once", async () => {
    await renderCard(statsFixture());

    expect(screen.getByText("Russo-Ukrainian War")).toBeInTheDocument();
    expect(screen.getByText("Drone")).toBeInTheDocument();
    // The count behind a leader isn't printed; the search the tile opens shows it.
    expect(screen.queryByText(/Russo-Ukrainian War · 9/)).not.toBeInTheDocument();
  });

  it("leaves a leaderless tile inert rather than linking nowhere", async () => {
    await renderCard(statsFixture({ top_conflicts: [], capture_devices: [] }));

    expect(screen.getAllByText("None")).toHaveLength(2);
    expect(
      screen.queryByRole("link", { name: /Top conflict/ })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /Top capture device/ })
    ).not.toBeInTheDocument();
    // The counted tiles still link: an empty ranked list says nothing about whether the analyst has events.
    expect(screen.getByRole("link", { name: /Geolocated/ })).toBeInTheDocument();
  });

  it("renders nothing for a profile with no events", async () => {
    apiFetch.mockResolvedValue(
      statsFixture({
        total_events: 0,
        geolocated_count: 0,
        detected_count: 0,
        top_conflicts: [],
        capture_devices: [],
      })
    );
    const { container } = render(<ProfileInsights username="ana" />);

    await vi.waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/users/ana/stats", expect.anything()),
    );
    expect(container).toBeEmptyDOMElement();
  });
});
