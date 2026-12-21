import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AssistRuns } from "./AssistRuns";
import { useApiResource } from "@/test/apiResourceStub";
import type { SearchHit } from "@/types";

vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

type AssistHit = Extract<SearchHit, { type: "assist" }>;

function renderRun(overrides: Partial<AssistHit> = {}) {
  const run: AssistHit = {
    type: "assist",
    title_highlight: null,
    is_graphic: false,
    id: "550e8400-e29b-41d4-a716-446655440000",
    mode: "geolocate",
    has_unverified_location: false,
    status: "succeeded",
    outcome: "place",
    title: "Bridge convoy clip",
    source_kind: "link",
    source_url: "https://x.com/user/status/123",
    thumbnail_url: "https://cdn.example.com/assist/r1/thumb.jpg",
    author: { username: "ana", avatar_url: null },
    published_event_id: null,
    duration_s: 252,
    created_at: "2026-04-12T10:00:00Z",
    finished_at: "2026-04-12T10:04:12Z",
    ...overrides,
  };
  useApiResource.mockReturnValue({ data: { hits: [run] } });
  render(<AssistRuns username="ana" />);
}

describe("AssistRuns", () => {
  it("renders the profile heading, description, and run link to /assist/<id>", () => {
    renderRun();

    expect(screen.getByRole("heading", { name: "Assist runs" })).toBeInTheDocument();
    expect(
      screen.getByText("ana's public geolocation and proof runs, newest first."),
    ).toBeInTheDocument();

    expect(screen.getByRole("link", { name: "See all" })).toHaveAttribute(
      "href",
      "/search?type=assist&author=ana",
    );
    const link = screen.getByRole("link", { name: "Bridge convoy clip" });
    expect(link).toHaveAttribute("href", "/assist/550e8400-e29b-41d4-a716-446655440000");
    expect(screen.getByText("Place found")).toBeInTheDocument();
    expect(screen.getByText("Geolocate")).toBeInTheDocument();
    expect(screen.getByText("4m 12s")).toBeInTheDocument();
  });

  it("renders proof runs with Build proof label and fallback title", () => {
    renderRun({
      id: "r2",
      mode: "prove",
      status: "running",
      outcome: null,
      title: null,
      source_url: null,
      thumbnail_url: null,
      duration_s: null,
    });

    expect(screen.getByRole("link", { name: "Proof run" })).toHaveAttribute("href", "/assist/r2");
    expect(screen.getByText("Build proof")).toBeInTheDocument();
    expect(screen.getByText("Running")).toBeInTheDocument();
  });
});
