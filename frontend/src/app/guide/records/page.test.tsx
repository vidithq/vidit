import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import RecordsGuidePage from "./page";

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
      "/cases/new",
      "/search",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
