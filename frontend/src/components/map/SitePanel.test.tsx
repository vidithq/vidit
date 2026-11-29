import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Site } from "@/lib/sites";
import { siteRow, siteSource } from "@/test/site";
import { SitePanel } from "./SitePanel";

const ZONE = {
  type: "Polygon" as const,
  coordinates: [
    [
      [37.8, 48.01],
      [37.81, 48.01],
      [37.81, 48.02],
      [37.8, 48.01],
    ] as [number, number][],
  ],
};

function source(id: string, title: string, capturedAt: string) {
  return siteSource({ id, title, captured_at: capturedAt, author: null });
}

const SITE = siteRow({
  id: "site-1",
  zone: ZONE,
  centroid: { lat: 48.015883, lng: 37.802411 },
  // Served oldest capture first; the panel shows the newest, as the site page opens on it.
  sources: [
    source("s1", "Older pass", "2026-01-05T09:00:00Z"),
    source("s2", "Newest pass", "2026-09-07T09:00:00Z"),
    source("s3", "Middle pass", "2026-05-01T09:00:00Z"),
  ],
  contours: [],
  created_at: "2026-01-06T00:00:00Z",
});

function renderPanel(site: Site) {
  render(
    <SitePanel
      resource={{ data: site, error: null, loading: false, refetch: () => {} }}
      onClose={() => {}}
    />,
  );
}

describe("SitePanel", () => {
  it("links the panel to the site page with a neutral heading and offers no separate link to it", () => {
    renderPanel(SITE);
    const heading = screen.getByRole("heading", { level: 2, name: "Depot" });
    expect(heading).toHaveClass("text-neutral-100");
    expect(heading).not.toHaveClass("text-orange-400");
    expect(within(heading).queryByRole("link")).toBeNull();
    const coverLink = screen.getByRole("link", { name: "Depot" });
    expect(coverLink).toHaveAttribute("href", "/sites/site-1");
    expect(coverLink).toHaveClass("absolute", "inset-0", "z-10");
    expect(screen.queryByText("Open the site page")).toBeNull();
    const authorLink = screen.getByRole("link", { name: "ana" });
    expect(authorLink).toHaveAttribute("href", "/profile/ana");
    expect(authorLink.closest(".z-20")).not.toBeNull();
  });

  it("shows the latest source alone, in the event panel's blocks", () => {
    renderPanel(SITE);
    expect(screen.getByText("Newest pass")).toBeInTheDocument();
    expect(screen.queryByText("Older pass")).toBeNull();
    expect(screen.queryByText("Middle pass")).toBeNull();
    const sections = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(sections).toEqual(["Sources", "Location", "Details"]);
    expect(screen.getByText("48.015883, 37.802411")).toBeInTheDocument();
  });
});
