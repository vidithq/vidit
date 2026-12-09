import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs, signedOut } from "@/test/auth";
import { authState, resetAuthStub, useAuth } from "@/test/authStub";
import { navState, push } from "@/test/navigationStub";
import { useApiResource } from "@/test/apiResourceStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  downloadSourceOsa: vi.fn(),
}));
vi.mock("@/lib/admin", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin")>()),
  setTakedown: vi.fn(),
}));
vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  duplicateSource: vi.fn(),
}));

import { setTakedown } from "@/lib/admin";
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
    duplicated_from_source_id: null,
    created_at: "2026-05-09T08:00:00Z",
    updated_at: "2026-05-09T08:00:00Z",
    event_citation_count: 0,
    case_citation_count: 0,
    hidden_at: null,
    can_edit: true,
    can_delete: true,
    cited_events: [],
    cited_cases: [],
    versions: [{ id: "src-1", version_no: 1, updated_at: "2026-05-09T08:00:00Z", note: null, event_citation_count: 0 }],
    next_version_no: 1,
    citing_events: [],
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  resetAuthStub();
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

  it("offers another signed-in analyst an icon-only ghost duplicate action", async () => {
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
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["v1: choose a version", "Duplicate to my sources", "Share", "Report"]);
    const duplicateBtn = within(actions).getByRole("button", { name: "Duplicate to my sources" });
    expect(duplicateBtn).toHaveTextContent("");
    expect(duplicateBtn.className.split(" ")).not.toContain("border");
    expect(duplicateBtn.className.split(" ")).toContain("sm:size-8");
    fireEvent.click(duplicateBtn);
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

  const SUPERSEDED = {
    head_id: "src-head",
    version_no: 2,
    can_edit: false,
    can_delete: false,
    updated_at: "2026-06-02T08:00:00Z",
    versions: [
      { id: "src-head", version_no: 3, updated_at: "2026-07-02T08:00:00Z", note: null, event_citation_count: 0 },
      { id: "src-1", version_no: 2, updated_at: "2026-06-02T08:00:00Z", note: null, event_citation_count: 1 },
    ],
  };

  it("heads a superseded version with the version banner, linked to the current version", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    const versions = SUPERSEDED.versions.map((version) =>
      version.version_no === 2 ? { ...version, note: "Recut the clip" } : version,
    );
    useApiResource.mockReturnValue({
      data: detail({ ...SUPERSEDED, versions }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    const link = screen.getByRole("link", { name: "View the current version" });
    expect(link).toHaveAttribute("href", "/sources/src-head");
    expect(link.parentElement).toHaveTextContent(
      "Version 2 of 3, edited by ana on 2 Jun 2026. View the current version.",
    );
    expect(screen.queryByText("Recut the clip")).toBeNull();
  });

  it("offers only the version selector on a superseded version, to its owner and to an admin", () => {
    for (const auth of [
      signedInAs(ANA.username, { id: ANA.id }),
      signedInAs("mod", { id: "u3", is_admin: true }),
    ]) {
      authState.isAdmin = auth.user?.is_admin ?? false;
      useAuth.mockReturnValue(auth);
      useApiResource.mockReturnValue({ data: detail(SUPERSEDED), error: null, refetch: vi.fn() });
      const { unmount } = render(<SourcePage />);
      const actions = screen.getByRole("complementary", { name: "Actions" });
      expect(
        [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
      ).toEqual(["v2: choose a version"]);
      unmount();
    }
  });

  it("offers its owner no Report on the current version once can_edit is false", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.queryByRole("button", { name: /Report/ })).toBeNull();
  });

  it("names the version a Cited by row cites when it is not the version shown", () => {
    useAuth.mockReturnValue(signedOut());
    const cited = (id: string, title: string, cited_version_no: number) => ({
      id,
      title,
      coords: null,
      occurred_date: null,
      is_graphic: false,
      status: "geolocated" as const,
      before_closed_status: null,
      owner: { id: "u2", username: "bob", avatar_url: null },
      geolocators: [],
      media: null,
      tags: [],
      conflicts: [],
      cited_version_no,
    });
    useApiResource.mockReturnValue({
      data: detail({
        version_no: 3,
        cited_events: [cited("ev-1", "Strike on the depot", 3), cited("ev-2", "Fire at the port", 1)],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.getAllByText(/Cites version/).map((el) => el.textContent)).toEqual([
      "·Cites version 1",
    ]);
  });

  it("lists stored versions newest first in the selector followed by History", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({
      data: detail({
        version_no: 4,
        versions: [
          { id: "src-1", version_no: 4, updated_at: "2026-07-02T08:00:00Z", note: null, event_citation_count: 0 },
          { id: "src-v2", version_no: 2, updated_at: "2026-06-02T08:00:00Z", note: null, event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "v4: choose a version" }));
    const items = within(screen.getByRole("menu", { name: "Versions" })).getAllByRole("menuitem");
    expect(
      items.map((el) => [el.getAttribute("aria-label") ?? el.textContent, el.getAttribute("href")]),
    ).toEqual([
      ["v4", "/sources/src-1"],
      ["v2", "/sources/src-v2"],
      ["History", "/sources/src-1/history"],
    ]);
    expect(items[0]).toHaveAttribute("aria-current", "page");
  });

  it("marks the version being read and links History to the head on a superseded version", () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({
        head_id: "src-head",
        version_no: 2,
        can_edit: false,
        can_delete: false,
        versions: [
          { id: "src-head", version_no: 3, updated_at: "2026-07-02T08:00:00Z", note: null, event_citation_count: 0 },
          { id: "src-1", version_no: 2, updated_at: "2026-06-02T08:00:00Z", note: null, event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    fireEvent.click(screen.getByRole("button", { name: "v2: choose a version" }));
    const items = within(screen.getByRole("menu", { name: "Versions" })).getAllByRole("menuitem");
    expect(items.map((el) => el.getAttribute("aria-current"))).toEqual([null, "page", null]);
    expect(items[2]).toHaveAttribute("aria-label", "History");
    expect(items[2]).toHaveAttribute("href", "/sources/src-head/history");
  });

  it("gives an admin Withhold between Share and Report, confirmed in place", async () => {
    authState.isAdmin = true;
    useAuth.mockReturnValue(signedInAs("mod", { id: "u3", is_admin: true }));
    const refetch = vi.fn();
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false }),
      error: null,
      refetch,
    });
    vi.mocked(setTakedown).mockResolvedValue({
      source_id: "src-1",
      title: "Bridge drone clip",
      hidden_at: "2026-06-01T00:00:00Z",
    });

    render(<SourcePage />);

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map(
        (el) => el.getAttribute("aria-label") ?? el.textContent,
      ),
    ).toEqual([
      "v1: choose a version",
      "Duplicate to my sources",
      "Share",
      "Withhold the source",
      "Report",
    ]);
    fireEvent.click(within(actions).getByRole("button", { name: "Withhold the source" }));
    expect(setTakedown).not.toHaveBeenCalled();
    fireEvent.click(within(actions).getByRole("button", { name: "Confirm withhold the source" }));
    await waitFor(() => expect(setTakedown).toHaveBeenCalledWith("source", "src-1", true));
    await waitFor(() => expect(refetch).toHaveBeenCalled());
  });

  it("gives an admin Restore at once on a withheld source", async () => {
    authState.isAdmin = true;
    useAuth.mockReturnValue(signedInAs("mod", { id: "u3", is_admin: true }));
    useApiResource.mockReturnValue({
      data: detail({ can_edit: false, can_delete: false, hidden_at: "2026-06-01T00:00:00Z" }),
      error: null,
      refetch: vi.fn(),
    });
    vi.mocked(setTakedown).mockResolvedValue({
      source_id: "src-1",
      title: "Bridge drone clip",
      hidden_at: null,
    });

    render(<SourcePage />);

    expect(screen.queryByRole("button", { name: "Withhold the source" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Restore the source" }));
    await waitFor(() => expect(setTakedown).toHaveBeenCalledWith("source", "src-1", false));
  });

  it("offers no Withhold or Restore to a reader who is not an admin", () => {
    for (const data of [detail({ can_edit: false }), detail({ hidden_at: "2026-06-01T00:00:00Z" })]) {
      useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
      useApiResource.mockReturnValue({ data, error: null, refetch: vi.fn() });
      const { unmount } = render(<SourcePage />);
      expect(screen.queryByRole("button", { name: /^(Withhold|Restore) the source$/ })).toBeNull();
      unmount();
    }
  });

  it("shows a Draft pill and omits the version selector on a v0 draft source", () => {
    useAuth.mockReturnValue(signedInAs(ANA.username, { id: ANA.id }));
    useApiResource.mockReturnValue({
      data: detail({
        version_no: 0,
        is_draft: true,
        next_version_no: 1,
        versions: [
          { id: "src-1", version_no: 0, updated_at: "2026-05-09T08:00:00Z", note: null, event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.getByText("Draft")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /choose a version/ })).toBeNull();
  });

  it("shows the draft banner on a superseded v0 version", () => {
    useAuth.mockReturnValue(signedOut());
    useApiResource.mockReturnValue({
      data: detail({
        id: "src-v0",
        head_id: "src-head",
        version_no: 0,
        is_draft: true,
        current_version_no: 1,
        versions: [
          { id: "src-head", version_no: 1, updated_at: "2026-06-02T08:00:00Z", note: null, event_citation_count: 0 },
          { id: "src-v0", version_no: 0, updated_at: "2026-05-09T08:00:00Z", note: null, event_citation_count: 1 },
        ],
      }),
      error: null,
      refetch: vi.fn(),
    });

    render(<SourcePage />);

    expect(screen.getByText(/The draft this source was published from, imported by/)).toBeInTheDocument();
  });
});
