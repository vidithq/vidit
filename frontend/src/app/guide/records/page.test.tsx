import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import RecordsGuidePage from "./page";
import SHOTS from "../../_shots/shots.json";

describe("/guide/records", () => {
  it("renders the overview, sources, sites, and cases sections behind stable anchors", () => {
    const { container } = render(<RecordsGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Sources, Sites, and Cases" }),
    ).toBeInTheDocument();
    for (const id of ["overview", "sources", "sites", "cases"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
  });

  it("links the creation routes for events, sources, sites, and cases", () => {
    const { container } = render(<RecordsGuidePage />);

    for (const href of [
      "/submit?mode=single",
      "/sources/new",
      "/sites/new",
      "/sites/new?tour=1",
      "/cases/new",
      "/search",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("numbers the new site screenshot from shots.json", () => {
    render(<RecordsGuidePage />);

    const shot = SHOTS.records["site-new"];
    const figure = screen.getByAltText(shot.alt).closest("figure")!;
    const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
    expect(legend).toEqual(shot.markers.map(({ label }, i) => `${i + 1}${label}`));
  });
});
