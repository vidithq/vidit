import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { push } from "@/test/navigationStub";
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch: (...args: Parameters<typeof apiFetch>) => apiFetch(...args),
}));

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

import { ApiError } from "@/lib/api";
import type { StandaloneSourceDetail } from "@/lib/sources";
import { source } from "@/test/eventDetail";
import { StandaloneSourceForm } from "./StandaloneSourceForm";

const SAVED: StandaloneSourceDetail = {
  ...source({ id: "src-new", title: "Harbor clip" }),
  owner: { id: "u1", username: "ana", avatar_url: null },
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
  matching_copies: [],
  versions: [{ id: "src-new", version_no: 1, updated_at: "2026-05-09T08:00:00Z", event_citation_count: 0 }],
  next_version_no: 1,
  movable_events: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  useApiResource.mockReturnValue({ data: [] });
  apiFetch.mockImplementation((path: string) => {
    if (path === "/tags") return Promise.resolve([]);
    if (path === "/sources/probe") return Promise.resolve({ matches: [] });
    return Promise.resolve(SAVED);
  });
});

describe("StandaloneSourceForm", () => {
  it("requires at least one link or file before publishing", async () => {
    render(<StandaloneSourceForm mode="create" />);

    fireEvent.click(screen.getByRole("button", { name: "Publish source" }));

    expect(await screen.findByText("Add at least one link or file.")).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("probes matching sources on URL entry and still allows publishing", async () => {
    apiFetch.mockImplementation((path: string) => {
      if (path === "/tags") return Promise.resolve([]);
      if (path === "/sources/probe") {
        return Promise.resolve({
          matches: [
            {
              id: "src-dup",
              title: "Existing clip",
              owner: { id: "u2", username: "bob", avatar_url: null },
              host: "t.me",
              links: [
                {
                  url: "https://t.me/channel/99",
                  posted_at: null,
                  posted_at_precision: "instant",
                  archived: null,
                },
              ],
              created_at: "2026-05-01T00:00:00Z",
              match_reason: "Same source URL",
              event_citation_count: 1,
              case_citation_count: 0,
            },
          ],
        });
      }
      return Promise.resolve(SAVED);
    });

    render(<StandaloneSourceForm mode="create" />);

    fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Harbor clip" } });
    fireEvent.change(screen.getByLabelText("Source link 1"), {
      target: { value: "https://t.me/channel/99" },
    });

    expect(await screen.findByText("You already have 1 matching source")).toBeInTheDocument();
    const matchLink = screen.getByRole("link", { name: "Existing clip" });
    expect(matchLink).toHaveAttribute("href", "/sources/src-dup");
    expect(matchLink).toHaveAttribute("target", "_blank");
    const warning = screen.getByRole("status");
    const editor = screen.getByRole("region", { name: "Source" });
    expect(warning.compareDocumentPosition(editor) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Publish source" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    expect(apiFetch).toHaveBeenCalledWith(
      "/sources",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("saves edits via PATCH /sources/{id} without running the duplicate probe", async () => {
    render(<StandaloneSourceForm mode="edit" initial={SAVED} />);

    fireEvent.change(screen.getByLabelText("Source title"), {
      target: { value: "Updated harbor clip" },
    });
    fireEvent.change(screen.getByLabelText("Source link 1"), {
      target: { value: "https://t.me/channel/99" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    expect(apiFetch).toHaveBeenCalledWith(
      "/sources/src-new",
      expect.objectContaining({ method: "PATCH" }),
    );
    expect(apiFetch).not.toHaveBeenCalledWith("/sources/probe", expect.anything());
  });

  it("deletes the source in edit mode after a confirming second click and navigates to the profile", async () => {
    render(<StandaloneSourceForm mode="edit" initial={SAVED} />);

    fireEvent.click(screen.getByRole("button", { name: "Delete this source" }));
    expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" });

    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this source" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" }),
    );
    await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana"));
  });

  it("disables Delete this source when can_delete is false and surfaces 409 errors on delete", async () => {
    const { rerender } = render(
      <StandaloneSourceForm mode="edit" initial={{ ...SAVED, can_delete: false }} />,
    );
    expect(screen.getByRole("button", { name: "Delete this source" })).toBeDisabled();

    apiFetch.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/tags") return Promise.resolve([]);
      if (init?.method === "DELETE") {
        return Promise.reject(
          new ApiError("Remove this source from its events before deleting it.", 409, "source_in_use"),
        );
      }
      return Promise.resolve(SAVED);
    });

    rerender(<StandaloneSourceForm mode="edit" initial={{ ...SAVED, can_delete: true }} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete this source" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this source" }));

    expect(
      await screen.findByText("Remove this source from its events before deleting it."),
    ).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  describe("when published events cite the source", () => {
    const CITED: StandaloneSourceDetail = {
      ...SAVED,
      role: null,
      version_no: 2,
      next_version_no: 3,
      movable_events: [
        { id: "ev-1", title: "Strike on the depot", occurred_date: "2026-06-01", approval_count: 2 },
        { id: "ev-2", title: "Fire at the port", occurred_date: null, approval_count: 0 },
      ],
    };

    const patchBody = () => {
      const call = apiFetch.mock.calls.find(([, init]) => init?.method === "PATCH");
      return JSON.parse(call![1].body as string);
    };

    it("asks which events move before a save that creates a version", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));

      const dialog = screen.getByRole("dialog", { name: "This change creates version 3" });
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", expect.anything());
      expect(within(dialog).getByRole("switch", { name: "Strike on the depot" })).toBeChecked();
      expect(within(dialog).getByText("1 Jun 2026 · approved by 2")).toBeInTheDocument();
      fireEvent.click(within(dialog).getByRole("switch", { name: "Fire at the port" }));

      fireEvent.click(within(dialog).getByRole("button", { name: "Save and move 1 event" }));
      expect(within(dialog).getByText("Add a version note.")).toBeInTheDocument();

      fireEvent.change(within(dialog).getByLabelText("Version note"), {
        target: { value: "Fixed the title" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: "Save and move 1 event" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).toMatchObject({
        title: "Corrected",
        move_event_ids: ["ev-1"],
        version_note: "Fixed the title",
      });
    });

    it("saves without moving, and disables the move once no event is picked", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));

      const dialog = screen.getByRole("dialog");
      fireEvent.click(within(dialog).getByRole("switch", { name: "Strike on the depot" }));
      fireEvent.click(within(dialog).getByRole("switch", { name: "Fire at the port" }));
      expect(within(dialog).getByRole("button", { name: "Save and move 0 events" })).toBeDisabled();
      fireEvent.click(within(dialog).getByRole("button", { name: "Save without moving" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).not.toHaveProperty("move_event_ids");
    });

    it("saves at once when the content stays the same", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.click(screen.getByRole("button", { name: "Save" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });
});
