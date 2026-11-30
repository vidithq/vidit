import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs, signedOut } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { navState, push } from "@/test/navigationStub";
import { useApiResource } from "@/test/apiResourceStub";
import { ApiError } from "@/lib/api";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  deleteStandaloneSource: vi.fn(),
}));

import { deleteStandaloneSource, type StandaloneSourceDetail } from "@/lib/sources";
import { source } from "@/test/eventDetail";
import SourcePage from "./page";

function detail(overrides: Partial<StandaloneSourceDetail> = {}): StandaloneSourceDetail {
  return {
    ...source({
      id: "src-1",
      title: "Bridge drone clip",
      media: {
        id: "m1",
        role: "source",
        storage_url: "/local-storage/clip.jpg",
        kind: "image",
        sha256: "a".repeat(64),
      },
    }),
    owner: { id: ANA.id, username: ANA.username, avatar_url: null },
    is_standalone: true,
    copied_from_source_id: null,
    created_at: "2026-05-09T08:00:00Z",
    updated_at: "2026-05-09T08:00:00Z",
    event_citation_count: 0,
    case_citation_count: 0,
    hidden_at: null,
    can_edit: true,
    can_delete: true,
    cited_events: [],
    cited_cases: [],
    matching_copies: [
      {
        id: "src-2",
        title: "Mirror clip",
        owner: { id: "u2", username: "bob", avatar_url: null },
        host: "t.me",
        links: [],
        capture_device: "drone",
        is_graphic: false,
        media: {
          id: "m2",
          role: "source",
          storage_url: "/local-storage/mirror.jpg",
          kind: "image",
          sha256: "b".repeat(64),
        },
        created_at: "2026-05-08T08:00:00Z",
        match_reason: "Same media file (SHA-256)",
        event_citation_count: 1,
        case_citation_count: 0,
      },
    ],
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  navState.params = { id: "src-1" };
});

describe("SourcePage", () => {
  it("renders SHA-256, Added, empty Cited by, Matching copies, and owner actions", async () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({ data: detail(), error: null, refetch: vi.fn() });

    render(<SourcePage />);

    expect(screen.getByRole("heading", { name: "Bridge drone clip" })).toBeInTheDocument();
    expect(screen.getByText("SHA-256")).toBeInTheDocument();
    expect(screen.getByText("Added")).toBeInTheDocument();
    expect(screen.getByText("Not cited by any event or case yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Mirror clip/ })).toHaveAttribute(
      "href",
      "/sources/src-2",
    );
    expect(screen.getByRole("link", { name: "Edit this source" })).toHaveAttribute(
      "href",
      "/sources/src-1/edit",
    );
    expect(screen.queryByRole("button", { name: "Report" })).toBeNull();
  });

  it("shows the 409 error notice when deleting a source still cited by a live event", async () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({ data: detail({ can_delete: false }), error: null, refetch: vi.fn() });
    vi.mocked(deleteStandaloneSource).mockRejectedValue(
      new ApiError("Remove this source from its events before deleting it.", 409, "source_in_use"),
    );

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "Delete this source" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this source" }));

    expect(
      await screen.findByText("Remove this source from its events before deleting it."),
    ).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("shows Report and hides owner actions for signed-out readers", async () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.getByRole("button", { name: "Report" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Edit this source" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete this source" })).toBeNull();

    await waitFor(() => expect(useApiResource).toHaveBeenCalledWith("/sources/src-1"));
  });
});
