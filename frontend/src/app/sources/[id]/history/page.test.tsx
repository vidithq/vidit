import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA } from "@/test/auth";
import { useApiResource } from "@/test/apiResourceStub";
import { navState } from "@/test/navigationStub";
import { source } from "@/test/eventDetail";
import type { StandaloneSourceDetail } from "@/lib/sources";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

import SourceHistoryPage from "./page";

function detail(overrides: Partial<StandaloneSourceDetail> = {}): StandaloneSourceDetail {
  return {
    ...source({
      id: "src-head",
      title: "Bridge drone clip",
      version_no: 2,
      current_version_no: 2,
    }),
    owner: { id: ANA.id, username: ANA.username, avatar_url: null },
    is_standalone: true,
    duplicated_from_source_id: null,
    created_at: "2026-05-09T08:00:00Z",
    updated_at: "2026-06-02T08:00:00Z",
    event_citation_count: 1,
    case_citation_count: 0,
    hidden_at: null,
    can_edit: true,
    can_delete: false,
    cited_events: [],
    cited_cases: [],
    versions: [
      {
        id: "src-head",
        version_no: 2,
        updated_at: "2026-06-02T08:00:00Z",
        note: "Recut the clip",
        event_citation_count: 0,
        changed_fields: ["file", "title"],
      },
      {
        id: "src-v1",
        version_no: 1,
        updated_at: "2026-05-09T08:00:00Z",
        note: null,
        event_citation_count: 1,
        changed_fields: null,
      },
    ],
    next_version_no: 3,
    citing_events: [],
    ...overrides,
  };
}

const row = (n: number) => screen.getByLabelText(`Version ${n}`).parentElement!;

beforeEach(() => {
  vi.clearAllMocks();
  navState.params = { id: "src-head" };
});

describe("SourceHistoryPage", () => {
  it("renders a loading state before the source arrives", () => {
    useApiResource.mockReturnValue({ data: null, error: null, refetch: vi.fn() });

    render(<SourceHistoryPage />);

    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });

  it("renders PageError with Back to search and retries on error", () => {
    const refetch = vi.fn();
    useApiResource.mockReturnValue({
      data: null,
      error: { title: "Something went wrong", message: "Could not load the source." },
      refetch,
    });

    render(<SourceHistoryPage />);

    expect(screen.getByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to search" })).toHaveAttribute(
      "href",
      "/search?type=source",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("lists every version newest first with changed fields, author, date, note, and links", () => {
    useApiResource.mockReturnValue({ data: detail(), error: null, refetch: vi.fn() });

    render(<SourceHistoryPage />);

    expect(useApiResource).toHaveBeenCalledWith("/sources/src-head");
    expect(screen.getByRole("heading", { name: "Version history" })).toBeInTheDocument();
    expect(screen.getByText("Bridge drone clip")).toBeInTheDocument();

    const numbers = screen.getAllByText(/^v[0-9]+$/).map((el) => el.textContent);
    expect(numbers).toEqual(["v2", "v1"]);

    expect(within(row(2)).getByText("File, Title")).toBeInTheDocument();
    expect(within(row(2)).getByText("Current")).toBeInTheDocument();
    expect(within(row(2)).getByText("ana")).toBeInTheDocument();
    expect(within(row(2)).getByText("2 Jun 2026")).toBeInTheDocument();
    expect(within(row(2)).getByText("Recut the clip")).toBeInTheDocument();
    expect(screen.getByLabelText("Version 2")).toHaveAttribute("href", "/sources/src-head");

    expect(within(row(1)).getByText("Published")).toBeInTheDocument();
    expect(within(row(1)).queryByText("Current")).toBeNull();
    expect(within(row(1)).getByText("ana")).toBeInTheDocument();
    expect(within(row(1)).getByText("9 May 2026")).toBeInTheDocument();
    expect(within(row(1)).queryByText("Recut the clip")).toBeNull();
    expect(screen.getByLabelText("Version 1")).toHaveAttribute("href", "/sources/src-v1");
  });

  it("marks the head as Current when opened from a superseded version id", () => {
    navState.params = { id: "src-v1" };
    useApiResource.mockReturnValue({
      data: detail({ id: "src-v1", head_id: "src-head", version_no: 1 }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourceHistoryPage />);

    expect(within(row(2)).getByText("Current")).toBeInTheDocument();
    expect(within(row(1)).queryByText("Current")).toBeNull();
  });
});
