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
  "working-with-others",
];

describe("/guide/tour", () => {
  it("holds the tour sections in order, each behind a stable anchor", () => {
    const { container } = render(<GuideTourPage />);

    const ids = Array.from(container.querySelectorAll("h2[id]")).map((h) => h.id);
    expect(ids).toEqual(ANCHORS);
  });

  it("links the map, search, map tutorial, and methodology guide", () => {
    const { container } = render(<GuideTourPage />);

    for (const href of ["/map", "/search", "/map?tour=1", "/methodology"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("numbers each screenshot's legend from the marker list the capture script reads", () => {
    render(<GuideTourPage />);

    for (const shot of Object.values(SHOTS.guide)) {
      const figure = screen.getByAltText(shot.alt).closest("figure")!;
      const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
      expect(legend).toEqual(shot.markers.map(({ name, note }, i) => `${i + 1}${name}${note}`));
    }
  });

  it("leads the approvals section with its screenshot", () => {
    render(<GuideTourPage />);

    const shotsIn = (id: string) =>
      Array.from(document.getElementById(id)!.closest("section")!.querySelectorAll("img")).map(
        (img) => img.getAttribute("alt"),
      );
    expect(shotsIn("working-with-others")).toEqual([SHOTS.guide.approvals.alt]);
  });
});
