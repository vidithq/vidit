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

import { ANA, signedInAs } from "@/test/auth";
import { useAuth } from "@/test/authStub";
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { ApiError } from "@/lib/api";
import type { StandaloneSourceDetail } from "@/lib/sources";
import { BOB, source } from "@/test/eventDetail";
import { StandaloneSourceForm } from "./StandaloneSourceForm";

const SAVED: StandaloneSourceDetail = {
  ...source({ id: "src-new", title: "Harbor clip" }),
  owner: { id: "u1", username: "ana", avatar_url: null },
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
  versions: [{ id: "src-new", version_no: 1, updated_at: "2026-05-09T08:00:00Z", note: null, event_citation_count: 0 }],
  next_version_no: 1,
  citing_events: [],
};

const visibleStatusBanners = () =>
  screen.queryAllByRole("status").filter((el) => !el.className.includes("sr-only"));

beforeEach(() => {
  vi.clearAllMocks();
  useAuth.mockReturnValue(signedInAs("ana", ANA));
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

  it("counts the missing link or file on the publish button until one is added", () => {
    render(<StandaloneSourceForm mode="create" />);
    expect(screen.getByText("1 missing: A link or file")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Source link 1"), {
      target: { value: "https://t.me/channel/99" },
    });
    expect(screen.queryByText(/missing:/)).toBeNull();
  });

  it("leaves going back to the back arrow, with no Cancel in edit mode", () => {
    render(<StandaloneSourceForm mode="edit" initial={SAVED} />);

    expect(screen.queryByRole("link", { name: "Cancel" })).toBeNull();
    expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
  });

  it("counts the missing link or file in edit mode too", () => {
    render(<StandaloneSourceForm mode="edit" initial={{ ...SAVED, links: [], media: null }} />);

    expect(screen.getByText("1 missing: A link or file")).toBeInTheDocument();
  });

  it("opens a click-time ConfirmDialog with grouped matches on publish without an inline banner", async () => {
    apiFetch.mockImplementation((path: string) => {
      if (path === "/tags") return Promise.resolve([]);
      if (path === "/sources/probe") {
        return Promise.resolve({
          matches: [
            {
              id: "src-own",
              title: "My existing clip",
              owner: { id: "u1", username: "ana", avatar_url: null },
              links: [
                {
                  url: "https://t.me/channel/99",
                  posted_at: null,
                  posted_at_precision: "instant",
                  archived: null,
                },
              ],
              is_draft: false,
              created_at: "2026-05-02T00:00:00Z",
              match_reason: "Same source URL",
              event_citation_count: 2,
              case_citation_count: 0,
            },
            {
              id: "src-dup",
              title: "Bob existing clip",
              owner: { id: "u2", username: "bob", avatar_url: null },
              links: [
                {
                  url: "https://t.me/channel/99",
                  posted_at: null,
                  posted_at_precision: "instant",
                  archived: null,
                },
              ],
              is_draft: false,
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

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        "/sources/probe",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(visibleStatusBanners()).toEqual([]);
    expect(screen.queryByText("2 matching sources on Vidit")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
    expect(apiFetch).not.toHaveBeenCalledWith("/sources", expect.anything());

    const dialog = screen.getByRole("dialog", { name: "2 matching sources on Vidit" });
    expect(within(dialog).getByText("Your sources")).toBeInTheDocument();
    expect(within(dialog).getByText("Other analysts")).toBeInTheDocument();
    expect(within(dialog).getByText(/bob/)).toBeInTheDocument();
    const ownLink = within(dialog).getByRole("link", { name: "My existing clip" });
    expect(ownLink).toHaveAttribute("href", "/sources/src-own");
    expect(ownLink).toHaveAttribute("target", "_blank");
    const foreignLink = within(dialog).getByRole("link", { name: "Bob existing clip" });
    expect(foreignLink).toHaveAttribute("href", "/sources/src-dup");
    expect(foreignLink).toHaveAttribute("target", "_blank");

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(apiFetch).not.toHaveBeenCalledWith("/sources", expect.anything());

    fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
    const reopen = screen.getByRole("dialog", { name: "2 matching sources on Vidit" });
    fireEvent.click(within(reopen).getByRole("button", { name: "Publish anyway" }));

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
    fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    expect(apiFetch).toHaveBeenCalledWith(
      "/sources/src-new",
      expect.objectContaining({ method: "PATCH" }),
    );
    expect(apiFetch).not.toHaveBeenCalledWith("/sources/probe", expect.anything());
  });

  it("sends posted_at at midnight UTC with day precision when only a posted date is entered, and flags a content change on edit", async () => {
    const PUBLIC: StandaloneSourceDetail = { ...SAVED, role: null, next_version_no: 2 };
    const { unmount } = render(<StandaloneSourceForm mode="create" />);

    fireEvent.change(screen.getByLabelText("Source link 1"), {
      target: { value: "https://t.me/channel/99" },
    });
    fireEvent.change(screen.getByLabelText("Posted date, source 1, t.me"), {
      target: { value: "2026-05-08" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish source" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    const postCall = apiFetch.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(postCall![1].body as string)).toMatchObject({
      links: [
        {
          url: "https://t.me/channel/99",
          posted_at: "2026-05-08T00:00:00Z",
          posted_at_precision: "day",
          snapshot_url: null,
        },
      ],
    });

    unmount();
    vi.clearAllMocks();
    apiFetch.mockImplementation((path: string) => {
      if (path === "/tags") return Promise.resolve([]);
      return Promise.resolve(SAVED);
    });
    render(<StandaloneSourceForm mode="edit" initial={PUBLIC} />);
    fireEvent.change(screen.getByLabelText("Posted date, source 1, t.me"), {
      target: { value: "2026-05-08" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
    // Detecting the posted date edit as a content change opens the version note dialog.
    expect(screen.getByRole("dialog", { name: "Version note" })).toBeInTheDocument();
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

  it("opens a blocked dialog when can_delete is false and surfaces 409 errors on delete", async () => {
    const { rerender } = render(
      <StandaloneSourceForm mode="edit" initial={{ ...SAVED, can_delete: false }} />,
    );
    expect(visibleStatusBanners()).toEqual([]);
    const deleteButton = screen.getByRole("button", { name: "Delete this source" });
    expect(deleteButton).not.toBeDisabled();

    fireEvent.click(deleteButton);
    const dialog = screen.getByRole("dialog", { name: "Cannot delete this source" });
    expect(
      within(dialog).getByText("Remove this source from your events before deleting it."),
    ).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    apiFetch.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/tags") return Promise.resolve([]);
      if (init?.method === "DELETE") {
        return Promise.reject(
          new ApiError("Remove this source from your events before deleting it.", 409, "source_in_use"),
        );
      }
      return Promise.resolve(SAVED);
    });

    rerender(<StandaloneSourceForm mode="edit" initial={{ ...SAVED, can_delete: true }} />);
    fireEvent.click(screen.getByRole("button", { name: "Delete this source" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete this source" }));

    expect(
      await screen.findByText("Remove this source from your events before deleting it."),
    ).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  describe("on a version no published event of the owner cites", () => {
    const PUBLIC: StandaloneSourceDetail = { ...SAVED, role: null, next_version_no: 2 };
    const patchBody = () => {
      const call = apiFetch.mock.calls.find(([, init]) => init?.method === "PATCH");
      return JSON.parse(call![1].body as string);
    };

    it("asks for the optional version note on the first click, as an event version does", async () => {
      render(<StandaloneSourceForm mode="edit" initial={PUBLIC} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));

      const panel = screen.getByRole("dialog", { name: "Version note" });
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", expect.anything());
      fireEvent.change(within(panel).getByLabelText("Version note"), {
        target: { value: "Fixed the title" },
      });
      fireEvent.click(within(panel).getByRole("button", { name: "Publish version 2" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).toMatchObject({ title: "Corrected", version_note: "Fixed the title" });
    });

    it("publishes without a note when the owner leaves it blank", async () => {
      render(<StandaloneSourceForm mode="edit" initial={PUBLIC} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
      fireEvent.click(
        within(screen.getByRole("dialog", { name: "Version note" })).getByRole("button", {
          name: "Publish version 2",
        }),
      );

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).not.toHaveProperty("version_note");
    });

    it("asks for no note on a write that creates no version", async () => {
      render(<StandaloneSourceForm mode="edit" initial={PUBLIC} />);
      fireEvent.click(screen.getByRole("button", { name: "Capture details" }));
      fireEvent.click(screen.getByRole("switch", { name: /graphic content/ }));
      fireEvent.click(screen.getByRole("button", { name: "Publish changes" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(screen.queryByRole("dialog", { name: "Version note" })).toBeNull();
    });
  });

  describe("when published events cite the source", () => {
    const citing = (
      id: string,
      title: string,
      overrides: Partial<StandaloneSourceDetail["citing_events"][number]> = {},
    ): StandaloneSourceDetail["citing_events"][number] => ({
      id,
      title,
      coords: null,
      occurred_date: null,
      is_graphic: false,
      status: "geolocated",
      before_closed_status: null,
      owner: { id: "u1", username: "ana", avatar_url: null },
      geolocators: [],
      media: null,
      tags: [],
      conflicts: [],
      cited_version_no: 1,
      approval_count: 0,
      ...overrides,
    });

    const CITED: StandaloneSourceDetail = {
      ...SAVED,
      role: null,
      version_no: 2,
      next_version_no: 3,
      citing_events: [
        citing("ev-1", "Strike on the depot", {
          occurred_date: "2026-06-01",
          approval_count: 2,
          cited_version_no: 2,
        }),
        citing("ev-2", "Fire at the port"),
      ],
    };

    const patchBody = () => {
      const call = apiFetch.mock.calls.find(([, init]) => init?.method === "PATCH");
      return JSON.parse(call![1].body as string);
    };

    it("asks which events to publish to before an edit that creates a version", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish version 3" }));

      const dialog = screen.getByRole("dialog", { name: "Publish to your events too?" });
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", expect.anything());
      expect(
        within(dialog).getByRole("switch", { name: "Include Strike on the depot" }),
      ).toBeChecked();
      expect(within(dialog).getByText(/Cites version 2/)).toBeInTheDocument();
      expect(within(dialog).getByText(/Approved by 2/)).toBeInTheDocument();
      expect(within(dialog).getByText(/Cites version 1/)).toBeInTheDocument();
      fireEvent.click(within(dialog).getByRole("switch", { name: "Include Fire at the port" }));
      expect(within(dialog).getByRole("button", { name: "1 missing: Version note" })).toBeInTheDocument();

      fireEvent.click(within(dialog).getByRole("button", { name: "Publish source and 1 event" }));
      expect(within(dialog).getByText("Add a version note.")).toBeInTheDocument();

      fireEvent.change(within(dialog).getByLabelText("Version note"), {
        target: { value: "Fixed the title" },
      });
      expect(within(dialog).queryByRole("button", { name: /missing/ })).toBeNull();
      fireEvent.click(within(dialog).getByRole("button", { name: "Publish source and 1 event" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).toMatchObject({
        title: "Corrected",
        publish_event_ids: ["ev-1"],
        version_note: "Fixed the title",
      });
    });

    it("toggles an event from its whole row", () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish version 3" }));

      const dialog = screen.getByRole("dialog");
      fireEvent.click(within(dialog).getByRole("button", { name: "Include Fire at the port" }));
      expect(within(dialog).getByRole("switch", { name: "Include Fire at the port" })).not.toBeChecked();
    });

    it("publishes the source only, and drops the events button once none is picked", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish version 3" }));

      const dialog = screen.getByRole("dialog");
      fireEvent.click(within(dialog).getByRole("switch", { name: "Include Strike on the depot" }));
      fireEvent.click(within(dialog).getByRole("switch", { name: "Include Fire at the port" }));
      expect(within(dialog).queryByRole("button", { name: /Publish source and/ })).toBeNull();
      expect(screen.queryByRole("dialog", { name: "Version note" })).toBeNull();
      fireEvent.change(within(dialog).getByLabelText("Version note"), {
        target: { value: "Recut the clip" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: "Publish source only" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).not.toHaveProperty("publish_event_ids");
      expect(patchBody()).toMatchObject({ version_note: "Recut the clip" });
    });

    it("names the next version from the start, and Publish changes for a graphic flag alone", () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      expect(screen.getByRole("button", { name: "Publish version 3" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Capture details" }));
      fireEvent.click(screen.getByRole("switch", { name: /graphic content/ }));
      expect(screen.getByRole("button", { name: "Publish changes" })).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Corrected" } });
      expect(screen.getByRole("button", { name: "Publish version 3" })).toBeInTheDocument();
    });

    it("publishes at once when the content stays the same", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);
      fireEvent.click(screen.getByRole("button", { name: "Publish version 3" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("publishes a v0 draft source with a single button and no version note prompt", async () => {
      const draft: StandaloneSourceDetail = {
        ...SAVED,
        version_no: 0,
        is_draft: true,
        next_version_no: 1,
        versions: [
          {
            id: SAVED.id,
            version_no: 0,
            updated_at: "2026-05-09T08:00:00Z",
            note: null,
            event_citation_count: 1,
          },
        ],
      };
      render(<StandaloneSourceForm mode="edit" initial={draft} />);

      const button = screen.getByRole("button", { name: "Publish source" });
      expect(button).not.toBeDisabled();
      fireEvent.click(button);

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(patchBody()).not.toHaveProperty("version_note");
    });

    it("opens a click-time ConfirmDialog summarizing v0 impact for citing draft events and cases", async () => {
      const draftCase: StandaloneSourceDetail["cited_cases"][number] = {
        id: "case-1",
        owner: SAVED.owner,
        title: "Harbor dossier",
        description: "<p>Notes</p>",
        description_text: "Notes",
        cover: [],
        tags: [],
        event_count: 1,
        source_count: 1,
        first_date: "2026-05-01",
        last_date: "2026-05-09",
        created_at: "2026-05-09T08:00:00Z",
        updated_at: "2026-05-09T08:00:00Z",
        hidden_at: null,
      };
      const draftSource: StandaloneSourceDetail = {
        ...SAVED,
        version_no: 0,
        is_draft: true,
        next_version_no: 1,
        can_delete: false,
        cited_events: [
          citing("ev-draft", "Unverified harbor strike", { status: "draft", cited_version_no: 0 }),
        ],
        cited_cases: [draftCase],
      };

      render(<StandaloneSourceForm mode="edit" initial={draftSource} />);

      expect(visibleStatusBanners()).toEqual([]);
      expect(screen.queryByText(/Publishing moves this draft source/)).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", expect.anything());

      const dialog = screen.getByRole("dialog", { name: "Publish this draft source?" });
      expect(
        within(dialog).getByText(
          "Publishing moves this draft source to version 1. Citing draft events stay in draft, and citing cases follow version 1.",
        ),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByRole("link", { name: "Unverified harbor strike" }),
      ).toHaveAttribute("href", "/events/ev-draft");
      expect(within(dialog).getByRole("link", { name: "Harbor dossier" })).toHaveAttribute(
        "href",
        "/cases/case-1",
      );

      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", expect.anything());

      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
      const reopen = screen.getByRole("dialog", { name: "Publish this draft source?" });
      fireEvent.click(within(reopen).getByRole("button", { name: "Publish source" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(apiFetch).toHaveBeenCalledWith(
        "/sources/src-new",
        expect.objectContaining({ method: "PATCH" }),
      );
    });

    it("includes v0 draft impact inside PublishCitingEventsDialog when edited content also affects published citing events", async () => {
      const draftWithPublished: StandaloneSourceDetail = {
        ...SAVED,
        role: null,
        version_no: 0,
        is_draft: true,
        next_version_no: 1,
        can_delete: false,
        citing_events: [citing("ev-pub", "Published bridge strike", { cited_version_no: 0 })],
        cited_events: [
          citing("ev-pub", "Published bridge strike", { cited_version_no: 0 }),
          citing("ev-draft", "Unverified harbor strike", { status: "draft", cited_version_no: 0 }),
        ],
      };

      render(<StandaloneSourceForm mode="edit" initial={draftWithPublished} />);
      expect(visibleStatusBanners()).toEqual([]);

      fireEvent.change(screen.getByLabelText("Source title"), { target: { value: "Updated draft" } });
      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));

      const dialog = screen.getByRole("dialog", { name: "Publish to your events too?" });
      expect(
        within(dialog).getByRole("switch", { name: "Include Published bridge strike" }),
      ).toBeChecked();
      expect(
        within(dialog).getByText(
          "Publishing moves this draft source to version 1. Citing draft events stay in draft.",
        ),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByRole("link", { name: "Unverified harbor strike" }),
      ).toHaveAttribute("href", "/events/ev-draft");

      fireEvent.click(within(dialog).getByRole("button", { name: "Publish source only" }));
      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    });

    it("combines v0 draft impact and probe matches in a single click-time dialog", async () => {
      apiFetch.mockImplementation((path: string) => {
        if (path === "/tags") return Promise.resolve([]);
        if (path === "/sources/probe") {
          return Promise.resolve({
            matches: [
              {
                id: "src-bob",
                title: "Bob verified harbor clip",
                owner: BOB,
                links: SAVED.links,
                is_draft: false,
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
      const draftSource: StandaloneSourceDetail = {
        ...SAVED,
        version_no: 0,
        is_draft: true,
        next_version_no: 1,
        can_delete: false,
        cited_events: [
          citing("ev-draft", "Unverified harbor strike", { status: "draft", cited_version_no: 0 }),
        ],
      };

      render(<StandaloneSourceForm mode="edit" initial={draftSource} />);

      await waitFor(() =>
        expect(apiFetch).toHaveBeenCalledWith(
          "/sources/probe",
          expect.objectContaining({ method: "POST" }),
        ),
      );
      expect(visibleStatusBanners()).toEqual([]);

      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
      const dialog = screen.getByRole("dialog", { name: "Publish this draft source?" });
      expect(
        within(dialog).getByText(
          "Publishing moves this draft source to version 1. Citing draft events stay in draft.",
        ),
      ).toBeInTheDocument();
      expect(within(dialog).getByText("Other analysts")).toBeInTheDocument();
      expect(
        within(dialog).getByRole("link", { name: "Bob verified harbor clip" }),
      ).toHaveAttribute("href", "/sources/src-bob");

      fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));
      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    });

    it("opens a click-time dialog with blocking owner events when can_delete is false", () => {
      const blocked: StandaloneSourceDetail = {
        ...SAVED,
        can_delete: false,
        cited_events: [
          citing("ev-own", "Owner depot strike", { owner: SAVED.owner }),
          citing("ev-other", "Bob strike", { owner: BOB }),
        ],
      };

      render(<StandaloneSourceForm mode="edit" initial={blocked} />);

      expect(visibleStatusBanners()).toEqual([]);
      expect(screen.queryByRole("link", { name: "Owner depot strike" })).toBeNull();

      const deleteButton = screen.getByRole("button", { name: "Delete this source" });
      expect(deleteButton).not.toBeDisabled();
      fireEvent.click(deleteButton);

      const dialog = screen.getByRole("dialog", { name: "Cannot delete this source" });
      expect(
        within(dialog).getByText("Remove this source from your events before deleting it."),
      ).toBeInTheDocument();
      expect(within(dialog).getByRole("link", { name: "Owner depot strike" })).toHaveAttribute(
        "href",
        "/events/ev-own",
      );
      expect(within(dialog).queryByRole("link", { name: "Bob strike" })).toBeNull();
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" });

      fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("opens a delete impact ConfirmDialog when cited by owner cases or other analysts", async () => {
      const ownerCase: StandaloneSourceDetail["cited_cases"][number] = {
        id: "case-own",
        owner: SAVED.owner,
        title: "My port dossier",
        description: "<p>Notes</p>",
        description_text: "Notes",
        cover: [],
        tags: [],
        event_count: 1,
        source_count: 1,
        first_date: null,
        last_date: null,
        created_at: "2026-05-09T08:00:00Z",
        updated_at: "2026-05-09T08:00:00Z",
        hidden_at: null,
      };
      const bobCase: StandaloneSourceDetail["cited_cases"][number] = {
        ...ownerCase,
        id: "case-bob",
        owner: BOB,
        title: "Bob dossier",
      };
      const citedForDelete: StandaloneSourceDetail = {
        ...SAVED,
        can_delete: true,
        cited_events: [citing("ev-bob", "Bob convoy", { owner: BOB })],
        cited_cases: [ownerCase, bobCase],
      };

      render(<StandaloneSourceForm mode="edit" initial={citedForDelete} />);

      fireEvent.click(screen.getByRole("button", { name: "Delete this source" }));
      expect(apiFetch).not.toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" });

      const dialog = screen.getByRole("dialog", { name: "Delete this source" });
      expect(within(dialog).getByText("Removed from your case:")).toBeInTheDocument();
      expect(within(dialog).getByRole("link", { name: "My port dossier" })).toHaveAttribute(
        "href",
        "/cases/case-own",
      );
      expect(
        within(dialog).getByText("Other analysts keep their own copy (nothing breaks):"),
      ).toBeInTheDocument();
      expect(within(dialog).getByRole("link", { name: "Bob convoy" })).toHaveAttribute(
        "href",
        "/events/ev-bob",
      );
      expect(within(dialog).getByRole("link", { name: "Bob dossier" })).toHaveAttribute(
        "href",
        "/cases/case-bob",
      );

      fireEvent.click(within(dialog).getByRole("button", { name: "Delete this source" }));
      await waitFor(() =>
        expect(apiFetch).toHaveBeenCalledWith("/sources/src-new", { method: "DELETE" }),
      );
      await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana"));
    });

    it("confirms a mismatched archived snapshot on create without an inline banner", async () => {
      render(<StandaloneSourceForm mode="create" />);

      fireEvent.change(screen.getByLabelText("Source link 1"), {
        target: { value: "https://t.me/channel/99" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Archive source 1, t.me" }));
      fireEvent.change(screen.getByLabelText("Archived copy of source 1, t.me"), {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      });

      expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
      const dialog = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
      expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();
      expect(apiFetch).not.toHaveBeenCalledWith("/sources", expect.anything());

      fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog")).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Publish source" }));
      const reopen = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
      fireEvent.click(within(reopen).getByRole("button", { name: "Publish anyway" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    });

    it("combines mismatched archived snapshot with Version note on a v1+ source edit without double dialogs", async () => {
      const PUBLIC: StandaloneSourceDetail = { ...SAVED, role: null, next_version_no: 2 };
      render(<StandaloneSourceForm mode="edit" initial={PUBLIC} />);

      fireEvent.click(screen.getByRole("button", { name: "Archive source 1, t.me" }));
      fireEvent.change(screen.getByLabelText("Archived copy of source 1, t.me"), {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      });
      expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Publish version 2" }));
      const dialog = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
      expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();
      fireEvent.change(within(dialog).getByLabelText("Version note"), {
        target: { value: "Added fallback mirror" },
      });
      fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));

      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
      expect(patchBody()).toMatchObject({ version_note: "Added fallback mirror" });
    });

    it("folds mismatched archived snapshot into PublishCitingEventsDialog when published events cite the source", async () => {
      render(<StandaloneSourceForm mode="edit" initial={CITED} />);

      fireEvent.click(screen.getByRole("button", { name: "Archive source 1, t.me" }));
      fireEvent.change(screen.getByLabelText("Archived copy of source 1, t.me"), {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      });
      expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Publish version 3" }));
      const dialog = screen.getByRole("dialog", { name: "Publish to your events too?" });
      expect(
        within(dialog).getByText("Archived snapshot looks like another link"),
      ).toBeInTheDocument();
      expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();

      fireEvent.click(within(dialog).getByRole("button", { name: "Publish source only" }));
      await waitFor(() => expect(push).toHaveBeenCalledWith("/sources/src-new"));
    });
  });
});
