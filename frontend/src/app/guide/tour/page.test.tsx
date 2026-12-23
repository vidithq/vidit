import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import GuideTourPage from "./page";
import SHOTS from "../../_shots/shots.json";

const ANCHORS = [
  "layout",
  "visibility",
  "reading-an-event",
  "working-with-others",
];

describe("/guide/tour", () => {
  it("holds the orientation sections in order, each behind a stable anchor", () => {
    const { container } = render(<GuideTourPage />);

    expect(screen.getByRole("heading", { name: "How Vidit works" })).toBeInTheDocument();
    const ids = Array.from(container.querySelectorAll("h2[id]")).map((h) => h.id);
    expect(ids).toEqual(ANCHORS);
  });

  it("links rail surfaces directly inside the layout legend and links methodology", () => {
    const { container } = render(<GuideTourPage />);

    for (const href of [
      "/map",
      "/submit",
      "/assist",
      "/feed",
      "/search",
      "/guide",
      "/notifications",
      "/settings",
      "/methodology",
    ]) {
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
