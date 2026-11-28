import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

import { type Case } from "@/lib/cases";
import { caseRow } from "@/test/case";

import { CasesSection } from "./CasesSection";

const page = (items: Case[]): Case[] => items;

/** A shelf of `count` cases, each with its own id and title. */
const shelf = (count: number): Case[] =>
  Array.from({ length: count }, (_, i) =>
    caseRow({ id: `c${i + 1}`, title: `Case ${i + 1}` }),
  );

describe("CasesSection", () => {
  it("reads the cases a visitor may see and opens each on its own page", () => {
    useApiResource.mockReturnValue({ data: page([caseRow()]) });

    render(<CasesSection username="ana" isOwn={false} />);

    expect(
      screen.getByRole("link", { name: "Kupiansk rail corridor" }),
    ).toHaveAttribute("href", "/cases/c1");
    expect(screen.getByText("5 events")).toBeInTheDocument();
    expect(screen.getByText("14 Mar 2026 to 16 Mar 2026")).toBeInTheDocument();
  });

  it("renders nothing for a visitor when the analyst has none to show", () => {
    useApiResource.mockReturnValue({ data: page([]) });

    const { container } = render(
      <CasesSection username="ana" isOwn={false} />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it("offers no create control to a visitor", () => {
    useApiResource.mockReturnValue({ data: page([caseRow()]) });

    render(<CasesSection username="ana" isOwn={false} />);

    expect(
      screen.queryByRole("link", { name: "New case" }),
    ).not.toBeInTheDocument();
  });

  it("sends the owner of an empty shelf to the create page", () => {
    useApiResource.mockReturnValue({ data: page([]) });

    render(<CasesSection username="ana" isOwn />);

    // A first-run surface keeps the heading and links to the create page.
    expect(screen.getByText("Cases")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "New case" }),
    ).toHaveAttribute("href", "/cases/new");
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
  });

  it("lists each case as an item: its span, its owner and its size", () => {
    useApiResource.mockReturnValue({ data: page([caseRow()]) });

    render(<CasesSection username="ana" isOwn={false} />);

    const link = screen.getByRole("link", { name: "Kupiansk rail corridor" });
    expect(link).toHaveAttribute("href", "/cases/c1");
    expect(link.parentElement).toHaveTextContent(
      /Case·14 Mar 2026 to 16 Mar 2026·A?ana5 events/,
    );
  });

  it("offers no expansion once the whole shelf is on screen", () => {
    useApiResource.mockReturnValue({ data: page(shelf(4)) });

    render(<CasesSection username="ana" isOwn={false} />);

    expect(useApiResource).toHaveBeenCalledWith(
      "/users/ana/cases?limit=5",
    );
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(4);
    expect(
      screen.queryByRole("link", { name: "See all" }),
    ).not.toBeInTheDocument();
  });

  it("sends the reader to the analyst's cases in search past four", () => {
    useApiResource.mockReturnValue({ data: page(shelf(5)) });

    render(<CasesSection username="ana" isOwn={false} />);

    // The section previews four; search walks the shelf, scoped to this analyst.
    expect(screen.getAllByRole("heading", { level: 3 })).toHaveLength(4);
    expect(screen.getByRole("link", { name: "See all" })).toHaveAttribute(
      "href",
      "/search?type=case&author=ana",
    );
  });

  it("renders nothing until the read lands", () => {
    useApiResource.mockReturnValue({ data: null });

    const { container } = render(<CasesSection username="ana" isOwn />);

    expect(container).toBeEmptyDOMElement();
  });
});
