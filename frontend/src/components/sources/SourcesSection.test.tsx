import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

import type { StandaloneSourceListItem } from "@/lib/sources";
import { source } from "@/test/eventDetail";
import { SourcesSection } from "./SourcesSection";

function sourceRow(overrides: Partial<StandaloneSourceListItem> = {}): StandaloneSourceListItem {
  return {
    ...source({ id: "s1", title: "Drone footage over depot" }),
    owner: { id: "u1", username: "ana", avatar_url: null },
    is_standalone: true,
    duplicated_from_source_id: null,
    created_at: "2026-05-09T08:00:00Z",
    updated_at: "2026-05-09T08:00:00Z",
    event_citation_count: 2,
    case_citation_count: 0,
    hidden_at: null,
    ...overrides,
  };
}

describe("SourcesSection", () => {
  it("renders the analyst's sources with See all and New source for the owner", () => {
    useApiResource.mockReturnValue({ data: [sourceRow()] });

    render(<SourcesSection username="ana" isOwn />);

    expect(useApiResource).toHaveBeenCalledWith("/users/ana/sources?limit=5");
    expect(screen.getByRole("link", { name: "Drone footage over depot" })).toHaveAttribute(
      "href",
      "/sources/s1",
    );
    expect(screen.getByRole("link", { name: "New source" })).toHaveAttribute("href", "/sources/new");
    expect(screen.getByRole("link", { name: "See all" })).toHaveAttribute(
      "href",
      "/search?type=source&author=ana",
    );
  });

  it("hides the empty section for visitors and shows a first-run CTA for the owner", () => {
    useApiResource.mockReturnValue({ data: [] });

    const { container, unmount } = render(<SourcesSection username="ana" isOwn={false} />);
    expect(container).toBeEmptyDOMElement();
    unmount();

    render(<SourcesSection username="ana" isOwn />);
    expect(screen.getByText("No sources yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New source" })).toHaveAttribute("href", "/sources/new");
    expect(screen.queryByRole("link", { name: "See all" })).toBeNull();
  });
});
