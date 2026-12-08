import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { navState } from "@/test/navigationStub";
import { CONFLICTS } from "@/test/taxonomy";
// jsdom cannot mount the map canvas (WebGL); it and the proof editor (its own test) keep a marker.
vi.mock("@/components/map/Map", () => import("@/test/mapStub"));
vi.mock("@/components/editor/RichTextEditor", () => import("@/test/richTextEditorStub"));

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

/** Whether `/conflicts` has answered. */
let conflictsLoaded = true;

vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => ({
    data: path === "/conflicts" && conflictsLoaded ? CONFLICTS : null,
    error: null,
    refetch: () => {},
  }),
}));

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

vi.mock("@/lib/events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/events")>()),
  createEvent: vi.fn(),
  createEventRequest: vi.fn(),
}));

/** Whether the browser offers a draft store: jsdom has no IndexedDB, so the form starts empty. */
let storesDrafts = false;
const storedDraft = vi.hoisted(() => ({ value: null as unknown }));

vi.mock("@/lib/drafts", () => ({
  canStoreDrafts: () => storesDrafts,
  readDraft: vi.fn(async () => storedDraft.value),
  writeDraft: vi.fn(async () => {}),
  clearDraft: vi.fn(async () => {}),
}));

import { clearDraft, readDraft, writeDraft } from "@/lib/drafts";
import { setSubmitHandoff } from "@/lib/osaHandoff";
import { blankLink, newSourceDraft } from "@/lib/sources";
import { standaloneSourceItem } from "@/test/eventDetail";
import { mediaItem } from "@/test/media";
import { pickOption } from "@/test/options";
import { FORM_INVALID_FIELD } from "@/components/ui/form-styles";
import { newCaseHref } from "@/lib/cases";
import { createEvent, createEventRequest } from "@/lib/events";
import { NEW_SOURCE_HREF, submitHref } from "@/lib/routes";
import { NEW_SITE_HREF } from "@/lib/sites";

import SubmitPage from "./page";

const announced = () => screen.queryByText(/^Fill in the required fields/);

beforeEach(() => {
  navState.search = "mode=single";
  useAuth.mockReturnValue(signedInAs("ana", ANA));
  conflictsLoaded = true;
  storesDrafts = false;
  storedDraft.value = null;
  apiFetch.mockResolvedValue([]);
});

describe("the submit form's gate", () => {
  it("flags the request floor in page order", () => {
    render(<SubmitPage />);

    fireEvent.click(screen.getByRole("button", { name: "Publish request" }));
    expect(announced()).toHaveTextContent("Title, Source file, Source URL.");
    expect(createEventRequest).not.toHaveBeenCalled();
  });

  it("flags the geolocation floor as the request floor plus the rest, in page order", async () => {
    render(<SubmitPage />);

    const proofCard = (await screen.findByTestId("rich-text-editor")).parentElement!;
    expect(proofCard.className).not.toContain(FORM_INVALID_FIELD);

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    expect(announced()).toHaveTextContent(
      "Title, Source file, Source URL, Proof, Coordinates, Conflict."
    );
    expect(proofCard.className).toContain(FORM_INVALID_FIELD);
    expect(createEvent).not.toHaveBeenCalled();
  });

  it("waits for the conflict options before it flags the geolocation floor", () => {
    conflictsLoaded = false;
    render(<SubmitPage />);

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Still loading the required Conflict/);
    expect(announced()).toBeNull();

    // The request floor does not need them, and its click clears the banner.
    fireEvent.click(screen.getByRole("button", { name: "Publish request" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(announced()).toHaveTextContent("Title");
  });
});

describe("the submit draft", () => {
  const source = {
    ...newSourceDraft(),
    captureDevice: "drone" as const,
    links: [{ ...blankLink(), url: "https://t.me/channel/42" }],
  };
  const stored = {
    form: {
      title: "Strike on a fuel depot",
      lat: "48.3112",
      lng: "38.0421",
      sources: [source],
      eventDate: "2026-10-20",
      eventTime: "14:05",
      proof: "<p>Shadows match.</p>",
      tagIds: [],
      conflictIds: ["c1"],
      siteLinks: [],
    },
    geolocators: [],
  };

  it("restores every field a reload left, for the signed-in analyst", async () => {
    storesDrafts = true;
    storedDraft.value = stored;
    render(<SubmitPage />);

    expect(await screen.findByDisplayValue("Strike on a fuel depot")).toBeInTheDocument();
    expect(readDraft).toHaveBeenLastCalledWith("submit:u1");
    expect(screen.getByRole("textbox", { name: "Latitude" })).toHaveValue("48.3112");
    expect(screen.getByRole("textbox", { name: "Longitude" })).toHaveValue("38.0421");
    expect(screen.getByRole("textbox", { name: "Source 1 link 1" })).toHaveValue(
      "https://t.me/channel/42"
    );
    expect(screen.getByDisplayValue("2026-10-20")).toBeInTheDocument();
    expect(screen.getByDisplayValue("14:05")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Russian invasion of Ukraine/ })).toBeInTheDocument();
  });

  it("stores each change, and drops the draft once a publish lands", async () => {
    storesDrafts = true;
    const upload = {
      id: "up1",
      kind: "image",
      purpose: "source",
      sha256: "0",
      original_filename: "frame.jpg",
      storage_url: "https://cdn.test/uploads/up1.jpg",
      expires_at: "2099-01-01T00:00:00Z",
    } as const;
    storedDraft.value = {
      ...stored,
      form: { ...stored.form, sources: [{ ...source, file: { state: "staged", upload } }] },
    };
    vi.mocked(createEventRequest).mockResolvedValue({ id: "r1" } as never);
    render(<SubmitPage />);

    const title = await screen.findByDisplayValue("Strike on a fuel depot");
    fireEvent.change(title, { target: { value: "Convoy on the bridge" } });
    await vi.waitFor(() =>
      expect(writeDraft).toHaveBeenLastCalledWith(
        "submit:u1",
        expect.objectContaining({ form: expect.objectContaining({ title: "Convoy on the bridge" }) })
      )
    );

    fireEvent.click(screen.getByRole("button", { name: "Publish request" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await vi.waitFor(() => expect(clearDraft).toHaveBeenCalledWith("submit:u1"));
  });
});

describe("the submit form's Linked sites", () => {
  it("picks a site by name, then asks what the event shows there", async () => {
    apiFetch.mockImplementation(async (path: string) =>
      path.startsWith("/sites/suggestions?q=")
        ? [{ id: "s2", name: "Bravo depot", kind: "depot", distance_m: null }]
        : [],
    );
    render(<SubmitPage />);

    fireEvent.click(screen.getByRole("button", { name: "Linked sites" }));
    const search = screen.getByRole("combobox", { name: "Search a site by name" });
    fireEvent.focus(search);
    fireEvent.change(search, { target: { value: "Bravo" } });
    fireEvent.click(await screen.findByRole("option", { name: /Bravo depot/ }));

    expect(screen.getByRole("link", { name: "Bravo depot" })).toHaveAttribute("href", "/sites/s2");
    expect(screen.getByRole("button", { name: "Remove Bravo depot" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Effect at Bravo depot" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    expect(announced()).toHaveTextContent(/Effect at a linked site\.$/);
  });
});

describe("the request intent on /submit?mode=single&intent=request", () => {
  it("folds Location, Proof, and Linked sites until expanded or flagged by Publish geolocation", async () => {
    navState.search = "mode=single&intent=request";
    const { unmount } = render(<SubmitPage />);

    expect(screen.queryByRole("heading", { name: "Location" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Proof" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Linked sites" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Add location and proof (optional)" }));
    expect(screen.getByRole("heading", { name: "Location" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Proof" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Linked sites" })).toBeInTheDocument();
    unmount();

    render(<SubmitPage />);
    expect(screen.queryByRole("heading", { name: "Location" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    expect(screen.getByRole("heading", { name: "Location" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Proof" })).toBeInTheDocument();
  });
});

describe("the submit chooser", () => {
  it("groups Import before New and links all eight paths", () => {
    navState.search = "";
    render(<SubmitPage />);

    const group = screen.getByRole("group", { name: "Submission mode" });
    expect(within(group).getByRole("region", { name: "Import" })).toBeInTheDocument();
    expect(within(group).getByRole("region", { name: "New" })).toBeInTheDocument();

    const tiles = within(group).getAllByRole("link");
    expect(tiles.map((tile) => [tile.querySelector("h3")?.textContent, tile.getAttribute("href")])).toEqual([
      ["OSA file", submitHref("osa")],
      ["Bulk import", submitHref("bulk")],
      ["From an X post", submitHref("xpost")],
      ["Geolocation", submitHref("single")],
      ["Request", submitHref("single", "request")],
      ["Source", NEW_SOURCE_HREF],
      ["Site", NEW_SITE_HREF],
      ["Case", newCaseHref()],
    ]);
  });

  it("names what each path needs", () => {
    navState.search = "";
    render(<SubmitPage />);

    const needs = (name: RegExp) => {
      const row = within(screen.getByRole("link", { name })).getByText("Needs").parentElement!;
      return [...row.children].slice(1).map((chip) => chip.textContent);
    };
    expect(needs(/^Geolocation/)).toEqual(["Title", "Source file", "Proof", "Coordinates", "Conflict"]);
    expect(needs(/^Request/)).toEqual(["Title", "Source file"]);
    expect(needs(/^Source/)).toEqual(["A link or file"]);
    expect(needs(/^Site/)).toEqual(["Name", "Kind", "Contour", "Capture date", "A link"]);
    expect(needs(/^Case/)).toEqual(["Title", "Description"]);
  });

  it("renders the clean OSA dropzone card without premature import actions on mode=osa", () => {
    navState.search = "mode=osa";
    render(<SubmitPage />);

    expect(screen.getByRole("heading", { name: "Import an OSA file" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Actions" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Import/i })).toBeNull();
  });
});

describe("OSA submit handoff", () => {
  it("populates the form from a pending handoff, shows warnings, and lets the user dismiss it", async () => {
    setSubmitHandoff({
      draft: {
        title: "Imported bridge event",
        lat: "48.4647",
        lng: "35.0462",
        sources: [
          {
            ...newSourceDraft(),
            title: "Clip one",
            links: [{ ...blankLink(), url: "https://t.me/channel/1" }],
          },
        ],
        eventDate: "2026-05-01",
        eventTime: "10:15",
        proof: "<p>Matched bridge pier.</p>",
        tagIds: [],
        conflictIds: ["c1"],
        siteLinks: [],
      },
      label: "Loaded from bridge.osa.json",
      warnings: ["Proof image proof.png was not bundled in this file."],
    });

    navState.search = "mode=single";
    render(<SubmitPage />);

    expect(await screen.findByText("Loaded from bridge.osa.json")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Imported bridge event")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Latitude" })).toHaveValue("48.4647");
    expect(screen.getByRole("textbox", { name: "Longitude" })).toHaveValue("35.0462");
    expect(screen.getByTestId("rich-text-editor")).toHaveValue("Matched bridge pier.");
    expect(
      screen.getByText("Proof image proof.png was not bundled in this file."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss notice" }));
    expect(screen.queryByText("Loaded from bridge.osa.json")).toBeNull();
  });
});

describe("attaching and editing an own shared source", () => {
  it("opens Publish to your other events too? and posts publish_event_ids and note on confirm", async () => {
    const shared = standaloneSourceItem({
      id: "src-shared",
      title: "Shared drone clip",
      owner: ANA,
      capture_device: "drone",
      media: mediaItem({ storage_url: "/local-storage/evidence.jpg" }),
    });
    apiFetch.mockImplementation((path: string) => {
      if (path.startsWith("/sources?scope=mine")) {
        return Promise.resolve({ items: [shared], total: 1 });
      }
      if (path === "/sources/src-shared") {
        return Promise.resolve({
          ...shared,
          can_edit: true,
          can_delete: false,
          cited_events: [],
          cited_cases: [],
          versions: [],
          next_version_no: 2,
          citing_events: [
            {
              id: "ev-2",
              title: "Convoy at bridge",
              coords: null,
              occurred_date: "2026-06-01",
              is_graphic: false,
              status: "geolocated",
              before_closed_status: null,
              requested_at: null,
              owner: ANA,
              geolocators: [],
              media: null,
              tags: [],
              conflicts: [],
              cited_version_no: 1,
              approval_count: 0,
            },
          ],
        });
      }
      return Promise.resolve([]);
    });
    vi.mocked(createEvent).mockResolvedValue({ id: "ev-new" } as never);

    render(<SubmitPage />);

    fireEvent.click(screen.getByRole("button", { name: "Attach existing" }));
    fireEvent.click(await screen.findByRole("option", { name: /Shared drone clip/ }));

    fireEvent.change(screen.getByRole("textbox", { name: "Source 1 link 1" }), {
      target: { value: "https://t.me/channel/999" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: /Title/ }), {
      target: { value: "Strike on depot" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Latitude" }), {
      target: { value: "48.3112" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Longitude" }), {
      target: { value: "38.0421" },
    });
    fireEvent.change(screen.getByTestId("rich-text-editor"), {
      target: { value: '<img src="https://cdn.test/p.jpg">' },
    });
    pickOption("Conflict", /Russian invasion of Ukraine/);

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish to your other events too?" });
    expect(within(dialog).getByText("Convoy at bridge")).toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText("Version note"), {
      target: { value: "Updated channel URL" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish with 1 other event" }));

    await vi.waitFor(() => expect(createEvent).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createEvent).mock.calls[0][0]).toMatchObject({
      note: "Updated channel URL",
      sources: [
        expect.objectContaining({
          source_id: "src-shared",
          publish_event_ids: ["ev-2"],
        }),
      ],
    });
  });
});
