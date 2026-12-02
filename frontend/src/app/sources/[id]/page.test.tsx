import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs, signedOut } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { navState, push } from "@/test/navigationStub";
import { useApiResource } from "@/test/apiResourceStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  downloadSourceOsa: vi.fn(),
}));
vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  duplicateSource: vi.fn(),
}));

import { downloadSourceOsa } from "@/lib/osa";
import { duplicateSource, type StandaloneSourceDetail } from "@/lib/sources";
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
    versions: [{ id: "src-1", version_no: 1, updated_at: "2026-05-09T08:00:00Z", event_citation_count: 0 }],
    next_version_no: 1,
    citing_events: [],
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  navState.params = { id: "src-1" };
});

describe("SourcePage", () => {
  it("renders SHA-256, Added, empty Cited by, and owner actions in unified order", async () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({ data: detail(), error: null, refetch: vi.fn() });

    render(<SourcePage />);

    expect(screen.getByRole("heading", { name: "Bridge drone clip" })).toBeInTheDocument();
    expect(screen.getByText("SHA-256")).toBeInTheDocument();
    expect(screen.getByText("Added")).toBeInTheDocument();
    expect(screen.getByText("Not cited by any event or case yet.")).toBeInTheDocument();
    expect(screen.queryByText(/Matching/)).toBeNull();
    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["v1: choose a version", "Edit this source", "Share"]);
    expect(within(actions).getByRole("link", { name: "Edit this source" })).toHaveAttribute(
      "href",
      "/sources/src-1/edit",
    );
    expect(screen.queryByRole("button", { name: "Delete this source" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Report" })).toBeNull();
  });

  it("exports the source as OSA JSON or ZIP from the Share popover", async () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false }),
      error: null,
      refetch: vi.fn(),
    });
    vi.mocked(downloadSourceOsa).mockResolvedValue("source-src-1.osa.json");

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Export OSA JSON" }));
    await waitFor(() => expect(downloadSourceOsa).toHaveBeenCalledWith("src-1", "json"));

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Export OSA package" }));
    await waitFor(() => expect(downloadSourceOsa).toHaveBeenCalledWith("src-1", "zip"));
  });

  it("shows Share then Report and hides owner actions for signed-out readers", async () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["v1: choose a version", "Share", "Report"]);
    expect(screen.queryByRole("link", { name: "Edit this source" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete this source" })).toBeNull();

    await waitFor(() => expect(useApiResource).toHaveBeenCalledWith("/sources/src-1"));
  });

  it("offers another signed-in analyst the duplicate as the record call to action", async () => {
    useAuth.mockReturnValue(signedInAs("bob", { id: "u2" }));
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false }),
      error: null,
      refetch: vi.fn(),
    });
    vi.mocked(duplicateSource).mockResolvedValue(detail({ id: "src-dup" }));

    render(<SourcePage />);

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map(
        (el) => el.getAttribute("aria-label") ?? el.textContent,
      ),
    ).toEqual(["v1: choose a version", "Duplicate to my sources", "Share", "Report"]);
    fireEvent.click(within(actions).getByRole("button", { name: "Duplicate to my sources" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-dup"));
    expect(duplicateSource).toHaveBeenCalledWith("src-1");
  });

  it("offers no duplicate to its owner, a visitor, or on a withheld source", () => {
    for (const [auth, data] of [
      [signedInAs(ANA.username, { id: ANA.id }), detail({ head_id: "src-head", can_edit: false })],
      [signedOut(), detail({ can_edit: false })],
      [signedInAs("bob", { id: "u2" }), detail({ can_edit: false, hidden_at: "2026-06-01T00:00:00Z" })],
    ] as const) {
      useAuth.mockReturnValue(auth);
      useApiResource.mockReturnValue({ data, error: null, refetch: vi.fn() });
      const { unmount } = render(<SourcePage />);
      expect(screen.queryByRole("button", { name: "Duplicate to my sources" })).toBeNull();
      unmount();
    }
  });

  it("links a superseded version to the current one and offers its owner no edit", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({
      data: detail({ head_id: "src-head", version_no: 1, can_edit: false, can_delete: false }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.getByText(/Version 1 of this source/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View the current version" })).toHaveAttribute(
      "href",
      "/sources/src-head",
    );
    expect(screen.queryByRole("link", { name: "Edit this source" })).toBeNull();
  });

  it("lists only the stored versions in the selector, newest first, with no history entry", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({
      data: detail({
        version_no: 4,
        versions: [
          { id: "src-1", version_no: 4, updated_at: "2026-07-02T08:00:00Z", event_citation_count: 0 },
          { id: "src-v2", version_no: 2, updated_at: "2026-06-02T08:00:00Z", event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "v4: choose a version" }));
    const items = within(screen.getByRole("menu", { name: "Versions" })).getAllByRole("menuitem");
    expect(items.map((el) => [el.textContent, el.getAttribute("href")])).toEqual([
      ["v4", "/sources/src-1"],
      ["v2", "/sources/src-v2"],
    ]);
    expect(items[0]).toHaveAttribute("aria-current", "page");
    expect(screen.queryByText("History")).toBeNull();
  });

  it("marks the version being read on the page of a superseded version", () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({
        head_id: "src-head",
        version_no: 2,
        can_edit: false,
        can_delete: false,
        versions: [
          { id: "src-head", version_no: 3, updated_at: "2026-07-02T08:00:00Z", event_citation_count: 0 },
          { id: "src-1", version_no: 2, updated_at: "2026-06-02T08:00:00Z", event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "v2: choose a version" }));
    const items = within(screen.getByRole("menu", { name: "Versions" })).getAllByRole("menuitem");
    expect(items.map((el) => el.getAttribute("aria-current"))).toEqual([null, "page"]);
  });
});
