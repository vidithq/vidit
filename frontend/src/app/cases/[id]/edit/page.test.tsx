import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { signedInAs, signedOut } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { caseRow, eventRow } from "@/test/case";
import { navState, push, replace } from "@/test/navigationStub";
import { textHtml } from "@/test/richTextEditorStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

vi.mock("@/components/editor/RichTextEditor", () => import("@/test/richTextEditorStub"));

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));
const actualApiResource = await vi.importActual<typeof import("@/hooks/useApiResource")>(
  "@/hooks/useApiResource",
);

vi.mock("@/lib/cases", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cases")>()),
  updateCase: vi.fn(),
  deleteCase: vi.fn(),
  fetchCaseSequence: vi.fn(),
  addEventToCase: vi.fn(),
  removeEventFromCase: vi.fn(),
  searchPickableEvents: vi.fn(),
}));

// The add block's first page of the analyst's events.
import { apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

// The add block's list is held empty: these specs lock in the diff the save writes.
const useCursorList = vi.fn();
vi.mock("@/hooks/useCursorList", () => ({
  useCursorList: () => useCursorList(),
}));

import {
  addEventToCase,
  deleteCase,
  fetchCaseSequence,
  removeEventFromCase,
  searchPickableEvents,
  updateCase,
  type Case,
} from "@/lib/cases";

import EditCasePage from "./page";

/** What the add block lists. */
function mockBrowse(items: unknown[]) {
  useCursorList.mockReturnValue({
    items: [],
    error: null,
    loading: false,
    loadingMore: false,
    hasMore: false,
    loadMore: vi.fn(),
    reload: vi.fn(),
  });
  apiFetchPage.mockResolvedValue({ items, nextCursor: null });
}

/** The page's read: the case it edits, served at its own path only. */
function mockRead(data: Case | null, error: string | null = null) {
  useApiResource.mockImplementation((path: string | null, loader?: never, fallback?: string) => {
    if (loader) return actualApiResource.useApiResource(path, loader, fallback);
    return {
      data: path === "/cases/c1" ? data : null,
      error: path === "/cases/c1" ? error : null,
      loading: false,
      refetch: vi.fn(),
    };
  });
}

/** The case the page opens on, served for `c1` only: the picker's first-block rows and the
 *  save's baseline. */
function mockSequence(...ids: string[]) {
  vi.mocked(fetchCaseSequence).mockImplementation(async (id) =>
    id === "c1" ? ids.map((e) => eventRow(e, `Strike ${e}`)) : [],
  );
}

/** Render, then wait for the two reads the form needs. */
async function renderPage() {
  render(<EditCasePage />);
  await screen.findByLabelText("Title");
}

beforeEach(() => {
  navState.params = { id: "c1" };
  navState.pathname = "/cases/c1/edit";
  useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
  mockRead(caseRow());
  vi.mocked(updateCase).mockResolvedValue(caseRow());
  mockSequence("e1", "e2");
  vi.mocked(addEventToCase).mockResolvedValue(undefined);
  vi.mocked(removeEventFromCase).mockResolvedValue(undefined);
  vi.mocked(searchPickableEvents).mockResolvedValue({ items: [], total: 0 });
  mockBrowse([]);
});

describe("EditCasePage", () => {
  it("bounces a signed-out visitor to the login form", () => {
    useAuth.mockReturnValue(signedOut());
    window.history.replaceState(null, "", "/cases/c1/edit");

    render(<EditCasePage />);

    expect(replace).toHaveBeenCalledWith("/login?next=%2Fcases%2Fc1%2Fedit");
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
  });

  it("opens on what the case currently says about itself, under a bare heading", async () => {
    await renderPage();

    expect(screen.getByLabelText("Title")).toHaveValue(
      "Kupiansk rail corridor",
    );
    // No subtitle naming the case: the Title field says it.
    expect(
      screen.getByRole("heading", { name: "Edit case" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: "Kupiansk rail corridor" }),
    ).not.toBeInTheDocument();
    // Seeded with the case's description; `find` because the form loads it through `next/dynamic`.
    expect(
      await screen.findByRole("textbox", { name: "Description" }),
    ).toHaveValue("Three days of strikes on the eastern approach.");
  });

  it("writes both details and returns to the case", async () => {
    await renderPage();
    fireEvent.change(screen.getByLabelText("Title"), {
      target: { value: "Kupiansk rail corridor, March" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    // Both fields and source_ids ride every write atomically.
    await waitFor(() =>
      expect(updateCase).toHaveBeenCalledWith(
        "c1",
        "Kupiansk rail corridor, March",
        textHtml("Three days of strikes on the eastern approach."),
        [],
      ),
    );
    expect(push).toHaveBeenCalledWith("/cases/c1");
  });

  it("opens the picker on what the case holds", async () => {
    await renderPage();

    expect(screen.getByRole("heading", { name: "Events (2)" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Remove Strike e1",
      }),
    ).toBeInTheDocument();
  });

  it("writes the difference the picker made, after the details", async () => {
    mockBrowse([eventRow("e4", "Strike on the depot")]);
    // Opens holding `e3` (removed below) and `e2` (kept); `e4` is added.
    mockSequence("e2", "e3");

    await renderPage();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove Strike e3",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Add event" }));
    fireEvent.click(await screen.findByRole("option", { name: /^Strike on the depot/ }));
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/cases/c1"));
    // Details first, then only what moved: a write per row would flood a long shelf.
    expect(updateCase).toHaveBeenCalled();
    expect(addEventToCase).toHaveBeenCalledWith("c1", "e4");
    expect(removeEventFromCase).toHaveBeenCalledWith("c1", "e3");
    expect(removeEventFromCase).toHaveBeenCalledTimes(1);
  });

  it("stops at the first refusal the difference meets", async () => {
    mockSequence("e1");
    vi.mocked(removeEventFromCase).mockRejectedValue(new Error("Nope."));

    await renderPage();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove Strike e1",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() =>
      expect(screen.getByText("Nope.")).toBeInTheDocument(),
    );
    expect(push).not.toHaveBeenCalled();
  });

  it("stays on the page and says why when the save is refused", async () => {
    vi.mocked(updateCase).mockRejectedValue(new Error("Title already used."));

    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() =>
      expect(screen.getByText("Title already used.")).toBeInTheDocument(),
    );
    expect(push).not.toHaveBeenCalled();
  });

  it("cancels back to the case, writing nothing", async () => {
    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(updateCase).not.toHaveBeenCalled();
    expect(push).toHaveBeenCalledWith("/cases/c1");
  });

  it("deletes the case on a second click, then lands on the owner's profile", async () => {
    vi.mocked(deleteCase).mockResolvedValue(undefined);

    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Delete this case" }));
    expect(deleteCase).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this case" }));
    await waitFor(() => expect(deleteCase).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana"));
  });

  it("keeps the case and shows the error when deleting fails", async () => {
    vi.mocked(deleteCase).mockRejectedValue(new Error("nope"));

    await renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Delete this case" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this case" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("nope");
    expect(push).not.toHaveBeenCalled();
  });

  it("refuses an analyst who does not own the case", () => {
    useAuth.mockReturnValue(signedInAs("bo", { id: "u2" }));

    render(<EditCasePage />);

    // The backend's 403 gate, stated before the form, with the way to the case.
    expect(
      screen.getByText(/You can only edit your own cases/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "View this case" }),
    ).toHaveAttribute("href", "/cases/c1");
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
  });

  it("says so when the read itself fails", () => {
    mockRead(null, "Not found");

    render(<EditCasePage />);

    expect(screen.getByText("Not found")).toBeInTheDocument();
  });
});
