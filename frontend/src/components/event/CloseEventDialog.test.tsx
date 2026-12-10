import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import { CloseEventDialog } from "./CloseEventDialog";
import { closeEvent, getEventClosePreview, type EventClosePreview } from "@/lib/events";
import type { EventDetail } from "@/types";

vi.mock("@/lib/events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/events")>()),
  closeEvent: vi.fn(),
  getEventClosePreview: vi.fn(),
}));

const mockClose = closeEvent as unknown as Mock;
const mockPreview = getEventClosePreview as unknown as Mock;

const EMPTY_PREVIEW: EventClosePreview = {
  unused_sources: [],
  kept_sources: [],
};

const ANA = { id: "u1", username: "ana", avatar_url: null };
const BOB = { id: "u2", username: "bob", avatar_url: null };

function previewSource(
  overrides: Partial<EventClosePreview["unused_sources"][number]> & { id: string },
): EventClosePreview["unused_sources"][number] {
  return {
    title: "",
    role: null,
    capture_device: null,
    captured_at: null,
    capture_position: null,
    is_graphic: false,
    links: [],
    tags: [],
    media: null,
    warnings: [],
    version_no: 1,
    is_draft: false,
    head_id: null,
    current_version_no: null,
    owner: ANA,
    created_at: "2026-05-01T00:00:00Z",
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockPreview.mockResolvedValue(EMPTY_PREVIEW);
});

describe("CloseEventDialog", () => {
  it("names the row it closes: a geolocation", async () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    expect(screen.getByRole("dialog", { name: "Close this geolocation" })).toBeInTheDocument();
    expect(screen.getByText("Close reason")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Close this geolocation" });
    expect(button).toBeInTheDocument();
    expect(screen.getByText(/Closing takes this geolocation back/)).toBeInTheDocument();
    await waitFor(() => expect(button).not.toBeDisabled());
  });

  it("names the row it closes: a draft", async () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="draft"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    expect(screen.getByText("Close reason")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Close this draft" });
    expect(button).toBeInTheDocument();
    await waitFor(() => expect(button).not.toBeDisabled());
  });

  it("requires a non-empty reason before calling the API", async () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    const button = screen.getByRole("button", { name: "Close this geolocation" });
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    expect(mockClose).not.toHaveBeenCalled();
    expect(
      screen.getByText("A reason is required to close this geolocation.")
    ).toBeInTheDocument();
  });

  it("sends the trimmed reason and reports the closed row", async () => {
    const closed = { id: "e1", status: "closed" } as EventDetail;
    mockClose.mockResolvedValue(closed);
    const onClosed = vi.fn();
    render(
      <CloseEventDialog
        eventId="e1"
        status="draft"
        onClosed={onClosed}
        onCancel={() => {}}
      />
    );
    const button = screen.getByRole("button", { name: "Close this draft" });
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "  AI-generated image  " },
    });
    fireEvent.click(button);
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "AI-generated image", {
        deleteSourceIds: [],
      })
    );
    await waitFor(() => expect(onClosed).toHaveBeenCalledWith(closed));
  });

  it("defaults each unused-source switch on for drafts and lets the owner toggle per source", async () => {
    mockPreview.mockResolvedValue({
      unused_sources: [
        previewSource({
          id: "s1",
          title: "Drone clip",
          links: [
            {
              url: "https://t.me/channel/1",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
          version_no: 0,
          is_draft: true,
        }),
        previewSource({
          id: "s2",
          title: "Ground photo",
          links: [
            {
              url: "https://t.me/channel/2",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
          version_no: 1,
          is_draft: false,
        }),
      ],
      kept_sources: [],
    } satisfies EventClosePreview);
    mockClose.mockResolvedValue({ id: "e1", status: "closed" } as EventDetail);

    const { unmount } = render(
      <CloseEventDialog
        eventId="e1"
        status="draft"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );

    const firstSwitch = await screen.findByRole("switch", {
      name: "Delete Drone clip",
    });
    const secondSwitch = screen.getByRole("switch", {
      name: "Delete Ground photo",
    });
    expect(firstSwitch).toHaveAttribute("aria-checked", "true");
    expect(secondSwitch).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("link", { name: "Drone clip" })).toHaveAttribute("href", "/sources/s1");
    expect(screen.getByText("Draft")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "False positive" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Close this draft" }));
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "False positive", {
        deleteSourceIds: ["s1", "s2"],
      })
    );

    unmount();
    mockClose.mockClear();

    render(
      <CloseEventDialog
        eventId="e1"
        status="draft"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    const keepSecondSwitch = await screen.findByRole("switch", {
      name: "Delete Ground photo",
    });
    fireEvent.click(keepSecondSwitch);
    expect(keepSecondSwitch).toHaveAttribute("aria-checked", "false");
    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "Keep photo" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Close this draft" }));
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "Keep photo", {
        deleteSourceIds: ["s1"],
      })
    );
  });

  it("defaults unused-source switches off for geolocated events and renders kept sources", async () => {
    mockPreview.mockResolvedValue({
      unused_sources: [
        previewSource({
          id: "s1",
          title: "",
          links: [
            {
              url: "https://t.me/channel/1",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
          is_draft: false,
        }),
      ],
      kept_sources: [
        {
          source: previewSource({
            id: "s2",
            title: "Shared clip",
            links: [
              {
                url: "https://t.me/channel/2",
                posted_at: null,
                posted_at_precision: "instant",
                archived: null,
              },
            ],
            owner: ANA,
          }),
          is_foreign: false,
          citing_events: [
            {
              id: "ev-2",
              title: "Convoy at bridge",
              coords: null,
              occurred_date: "2026-05-01",
              is_graphic: false,
              status: "geolocated",
              before_closed_status: null,
              owner: ANA,
              geolocators: [],
              media: null,
              tags: [],
              conflicts: [],
            },
          ],
          citing_cases: [
            {
              id: "c-1",
              title: "River crossing",
              description: "",
              description_text: "",
              owner: ANA,
              event_count: 3,
              source_count: 1,
              first_date: null,
              last_date: null,
              cover: [],
              tags: [],
              created_at: "2026-05-01T00:00:00Z",
              updated_at: "2026-05-01T00:00:00Z",
              hidden_at: null,
            },
          ],
          hidden_event_count: 1,
          hidden_case_count: 0,
        },
        {
          source: previewSource({
            id: "s3",
            title: "Foreign clip",
            owner: BOB,
          }),
          is_foreign: true,
          citing_events: [],
          citing_cases: [],
          hidden_event_count: 0,
          hidden_case_count: 0,
        },
      ],
    } satisfies EventClosePreview);
    mockClose.mockResolvedValue({ id: "e1", status: "closed" } as EventDetail);

    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );

    const toggle = await screen.findByRole("switch", {
      name: "Delete t.me",
    });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("link", { name: "t.me" })).toHaveAttribute("href", "/sources/s1");
    expect(screen.getByRole("link", { name: "Shared clip" })).toHaveAttribute("href", "/sources/s2");
    expect(screen.getByRole("link", { name: "Convoy at bridge" })).toHaveAttribute("href", "/events/ev-2");
    expect(screen.getByRole("link", { name: "River crossing" })).toHaveAttribute("href", "/cases/c-1");
    expect(screen.getByText(/1 other event/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Foreign clip" })).toHaveAttribute("href", "/sources/s3");
    expect(screen.getByText("Owned by bob")).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "Wrong town" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Close this geolocation" }));
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "Wrong town", {
        deleteSourceIds: ["s1"],
      })
    );
  });

  it("still allows closing safely if the preview request fails", async () => {
    mockPreview.mockRejectedValue(new Error("Network error"));
    mockClose.mockResolvedValue({ id: "e1", status: "closed" } as EventDetail);

    render(
      <CloseEventDialog
        eventId="e1"
        status="draft"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );

    const button = screen.getByRole("button", { name: "Close this draft" });
    await waitFor(() => expect(button).not.toBeDisabled());
    expect(screen.queryByRole("switch")).toBeNull();
    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "Not verifiable" },
    });
    fireEvent.click(button);
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "Not verifiable", {
        deleteSourceIds: [],
      })
    );
  });

  it("cancel dismisses without closing", () => {
    const onCancel = vi.fn();
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={onCancel}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalled();
    expect(mockClose).not.toHaveBeenCalled();
  });
});
