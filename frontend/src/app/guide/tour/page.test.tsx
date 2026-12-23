import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import GuideTourPage from "./page";
import SHOTS from "../../_shots/shots.json";

const ANCHORS = [
  "layout",
  "map-and-search",
  "reading-an-event",
  "statuses",
  "bringing-your-work-in",
  "working-with-others",
  "settings",
];

describe("/guide/tour", () => {
  it("holds the tour sections in order, each behind a stable anchor", () => {
    const { container } = render(<GuideTourPage />);

    const ids = Array.from(container.querySelectorAll("h2[id]")).map((h) => h.id);
    expect(ids).toEqual(ANCHORS);
  });

  it("links every import entry, manual submit, Assist, and records guides", () => {
    const { container } = render(<GuideTourPage />);

    for (const href of [
      "/map?tour=1",
      "/import#detection",
      "/import#archive",
      "/import#paste",
      "/import#bot",
      "/import#osa",
      "/guide/submit",
      "/guide/assist",
      "/guide/records",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("numbers each screenshot's legend from the marker list the capture script reads", () => {
    render(<GuideTourPage />);

    for (const shot of Object.values(SHOTS.guide)) {
      const figure = screen.getByAltText(shot.alt).closest("figure")!;
      const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
      expect(legend).toEqual(shot.markers.map(({ label }, i) => `${i + 1}${label}`));
    }
  });

  it("leads the signed-in sections with their screenshots", () => {
    render(<GuideTourPage />);

    const shotsIn = (id: string) =>
      Array.from(document.getElementById(id)!.closest("section")!.querySelectorAll("img")).map(
        (img) => img.getAttribute("alt"),
      );
    expect(shotsIn("working-with-others")).toEqual([SHOTS.guide.approvals.alt, SHOTS.guide.feed.alt]);
    expect(shotsIn("settings")).toEqual([SHOTS.guide.notifications.alt]);
  });
});
