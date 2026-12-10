import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FIELD_HELP } from "@/lib/fieldHelp";
import { ANA, signedInAs } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { eventDetail, source as urlSource } from "@/test/eventDetail";
import { mediaItem } from "@/test/media";
import { navState, replace } from "@/test/navigationStub";
import { pickOption } from "@/test/options";
import { CONFLICTS } from "@/test/taxonomy";
import type { EventDetail } from "@/types";

vi.mock("@/components/map/Map", () => import("@/test/mapStub"));
vi.mock("@/components/editor/RichTextEditor", () => import("@/test/richTextEditorStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

const refreshCount = vi.fn();
vi.mock("@/contexts/DetectionsContext", () => ({
  useDetectionsCount: () => ({ count: 3, refresh: refreshCount }),
}));

const refetchQueue = vi.fn();
let lastPaths: string[] = [];
let queueError: { title: string | null; message: string; fields: Record<string, string> } | null =
  null;
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => {
    if (path !== null) lastPaths.push(path);
    const isQueue = path?.startsWith("/events/detections") ?? false;
    return {
      data: path === null || (isQueue && queueError) ? null : resource(path),
      error: isQueue ? queueError : null,
      loading: false,
      refetch: isQueue ? refetchQueue : () => {},
    };
  },
}));

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

vi.mock("@/lib/events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/events")>()),
  saveVersion: vi.fn(),
  closeEvent: vi.fn(),
  getEventClosePreview: vi.fn(),
}));

import { closeEvent, getEventClosePreview, saveVersion } from "@/lib/events";

import DraftsPage from "./page";

const saveVersionMock = vi.mocked(saveVersion);
const closeMock = vi.mocked(closeEvent);
const closePreviewMock = vi.mocked(getEventClosePreview);

const MEDIA = mediaItem({ storage_url: "/local-storage/evidence.jpg" });

function detectionFixture(
  id: string,
  title: string,
  overrides: Partial<EventDetail> = {},
): EventDetail {
  return eventDetail(id, title, {
    status: "draft",
    version_no: 0,
    origin: "x_bot",
    origin_url: "https://x.com/analyst/status/1",
    sources: [urlSource({ capture_device: null, media: MEDIA })],
    proof: '<img src="https://cdn.test/p.jpg">',
    geolocated_at: null,
    ...overrides,
  });
}

let queueItems: EventDetail[] = [];
let readyTotal = 0;
let incompleteTotal = 0;

function resource(path: string) {
  if (path.startsWith("/events/detections")) {
    return {
      items: queueItems,
      total: queueItems.length,
      page: 1,
      per_page: 100,
      ready_total: readyTotal,
      incomplete_total: incompleteTotal,
    };
  }
  if (path === "/conflicts") return CONFLICTS;
  if (path === "/conflicts/suggested") return CONFLICTS;
  if (path === "/tags/suggested") return [];
  if (path.endsWith("/site-links")) return [];
  if (path.startsWith("/sites/suggestions")) return [];
  return null;
}

function queueBar() {
  return screen.getByRole("navigation", { name: "Draft queue" });
}

function openQueueDialog() {
  const trigger = within(queueBar()).getByRole("button", { name: /Draft \d+ of \d+|Draft queue/ });
  fireEvent.click(trigger);
  return screen.getByRole("dialog", { name: "Draft queue" });
}

beforeEach(() => {
  navState.params = { username: "ana" };
  useAuth.mockReturnValue(signedInAs("ana", ANA));
  lastPaths = [];
  queueError = null;
  apiFetch.mockResolvedValue([]);
  saveVersionMock.mockReset();
  closeMock.mockReset();
  queueItems = [
    detectionFixture("d1", "Strike near Bakhmut"),
    detectionFixture("d2", "Convoy north of El Fasher", { origin: "azimut", origin_url: null }),
    detectionFixture("d3", "Bridge span over Oskil", { proof: "<p></p>" }),
  ];
  readyTotal = 2;
  incompleteTotal = 1;
});

describe("DraftsPage review workspace", () => {
  it("opens the first draft directly in the edit form under the compact queue bar and syncs ?id", async () => {
    render(<DraftsPage />);

    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Strike near Bakhmut");
    expect(await screen.findByTestId("rich-text-editor")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Draft queue" })).toBeNull();

    const bar = queueBar();
    expect(within(bar).getByText("Draft 1 of 3")).toBeInTheDocument();
    expect(within(bar).getByText("2 ready · 1 incomplete")).toBeInTheDocument();

    const dialog = openQueueDialog();
    expect(within(dialog).getByRole("button", { name: "Strike near Bakhmut" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    expect(within(dialog).getByText("Azimut")).toBeInTheDocument();
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/profile/ana/drafts?id=d1", {
        scroll: false,
      }),
    );
  });

  it("opens the exact draft named by ?id", () => {
    navState.search = "id=d2";
    render(<DraftsPage />);

    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
    expect(within(queueBar()).getByText("Draft 2 of 3")).toBeInTheDocument();

    const dialog = openQueueDialog();
    expect(
      within(dialog).getByRole("button", { name: "Convoy north of El Fasher" }),
    ).toHaveAttribute("aria-current", "true");
    expect(replace).not.toHaveBeenCalled();
  });

  it("switches drafts with Previous, Next, and the queue popover", () => {
    render(<DraftsPage />);
    const bar = queueBar();

    expect(within(bar).getByRole("button", { name: "Previous" })).toBeDisabled();

    const dialog = openQueueDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: "Convoy north of El Fasher" }));
    expect(screen.queryByRole("dialog", { name: "Draft queue" })).toBeNull();
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
    expect(replace).toHaveBeenCalledWith("/profile/ana/drafts?id=d2", {
      scroll: false,
    });

    fireEvent.click(within(bar).getByRole("button", { name: "Next" }));
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Bridge span over Oskil");
    expect(within(bar).getByRole("button", { name: "Next" })).toBeDisabled();

    fireEvent.click(within(bar).getByRole("button", { name: "Previous" }));
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
  });

  it("refetches the filtered queue on readiness change and explains Ready and Incomplete", () => {
    render(<DraftsPage />);
    const dialog = openQueueDialog();

    const help = within(dialog).getByRole("button", {
      name: FIELD_HELP.detection_queue_filter.label,
    });
    fireEvent.focus(help);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("adds the conflict and publishes it");

    fireEvent.click(within(dialog).getByRole("button", { name: "Ready" }));
    expect(lastPaths).toContain("/events/detections?page=1&per_page=100&readiness=ready");

    fireEvent.click(within(dialog).getByRole("button", { name: "Incomplete" }));
    expect(lastPaths).toContain("/events/detections?page=1&per_page=100&readiness=incomplete");
  });

  it("advances to the next draft after publishing and refreshes the queue", async () => {
    saveVersionMock.mockResolvedValue(
      detectionFixture("d1", "Strike near Bakhmut", { status: "geolocated", version_no: 1 }),
    );
    render(<DraftsPage />);

    // Pick the suggested conflict in one click and set the capture device.
    fireEvent.click(
      screen.getByRole("button", { name: "Add Russian invasion of Ukraine (2022-present)" }),
    );
    pickOption(/capture device$/, "Drone");

    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue(
        "Convoy north of El Fasher",
      ),
    );
    expect(replace).toHaveBeenCalledWith("/profile/ana/drafts?id=d2", {
      scroll: false,
    });
    expect(refetchQueue).toHaveBeenCalledTimes(1);
    expect(refreshCount).toHaveBeenCalledTimes(1);
  });

  it("confirms owned v0 draft sources in a click-time dialog without an inline banner", async () => {
    queueItems = [
      detectionFixture("d1", "Strike near Bakhmut", {
        sources: [
          urlSource({
            id: "s-draft",
            title: "Draft drone footage",
            version_no: 0,
            is_draft: true,
            capture_device: "drone",
            media: MEDIA,
          }),
        ],
      }),
      detectionFixture("d2", "Convoy north of El Fasher", { origin: "azimut", origin_url: null }),
    ];
    saveVersionMock.mockResolvedValue(
      detectionFixture("d1", "Strike near Bakhmut", { status: "geolocated", version_no: 1 }),
    );
    render(<DraftsPage />);

    expect(screen.queryByText(/also publishes/)).toBeNull();

    fireEvent.click(
      screen.getByRole("button", { name: "Add Russian invasion of Ukraine (2022-present)" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Publish geolocation" }));

    const dialog = await screen.findByRole("dialog", { name: "Publish geolocation?" });
    expect(within(dialog).getByRole("link", { name: "Draft drone footage" })).toHaveAttribute(
      "href",
      "/sources/s-draft",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Publish" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue(
        "Convoy north of El Fasher",
      ),
    );
  });

  it("advances to the next draft after closing", async () => {
    closePreviewMock.mockResolvedValue({ unused_sources: [], kept_sources: [] });
    closeMock.mockResolvedValue(detectionFixture("d1", "Strike near Bakhmut", { status: "closed" }));
    render(<DraftsPage />);

    const actions = screen.getByRole("complementary", { name: "Actions" });
    fireEvent.click(within(actions).getByRole("button", { name: "Close this draft" }));
    const dialog = screen.getByRole("dialog", { name: "Close this draft" });
    const confirm = within(dialog).getByRole("button", { name: "Close this draft" });
    await waitFor(() => expect(confirm).not.toBeDisabled());
    fireEvent.change(within(dialog).getByLabelText(/Close reason/), {
      target: { value: "Duplicate." },
    });
    fireEvent.click(confirm);

    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue(
        "Convoy north of El Fasher",
      ),
    );
    expect(refetchQueue).toHaveBeenCalledTimes(1);
  });

  it("shows a clean empty state when the queue has no drafts", () => {
    queueItems = [];
    readyTotal = 0;
    incompleteTotal = 0;
    render(<DraftsPage />);

    expect(screen.getByText("Nothing left to review.")).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Draft queue" })).toBeNull();
  });

  it("states a failed queue read in the error banner", () => {
    queueError = { title: null, message: "Server error", fields: {} };
    render(<DraftsPage />);

    expect(screen.getByRole("alert")).toHaveTextContent("Server error");
  });
});
