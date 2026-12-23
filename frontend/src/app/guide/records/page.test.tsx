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
    for (const item of ["Name", "Kind", "Contour", "Capture date", "A link"]) {
      expect(screen.getByText(item)).toBeInTheDocument();
    }
    expect(screen.getByText("Site owner")).toBeInTheDocument();
    expect(screen.getByText("Any signed-in analyst")).toBeInTheDocument();
    expect(screen.getByText("Event owner")).toBeInTheDocument();
  });

  it("links the creation routes for sources, sites, cases, and search without a site tour link", () => {
    const { container } = render(<RecordsGuidePage />);

    for (const href of ["/sources/new", "/sites/new", "/cases/new", "/search"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
    expect(container.querySelector('a[href="/sites/new?tour=1"]')).toBeNull();
  });
});
