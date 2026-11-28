import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FIELD_HELP } from "@/lib/fieldHelp";
import { ANA, signedInAs } from "@/test/auth";
import { eventDetail, source as urlSource } from "@/test/eventDetail";
import { pickOption } from "@/test/options";
import type { Conflict, EventDetail } from "@/types";

vi.mock("@/components/map/Map", () => import("@/test/mapStub"));
vi.mock("@/components/editor/RichTextEditor", () => ({
  default: () => <div data-testid="proof-editor" />,
}));

const replace = vi.fn();
let queryId: string | null = null;
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace, back: vi.fn() }),
  useParams: () => ({ username: "ana" }),
  useSearchParams: () => new URLSearchParams(queryId ? `id=${queryId}` : ""),
}));

vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => signedInAs("ana", ANA),
}));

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
}));

import { closeEvent, saveVersion } from "@/lib/events";

import DetectionsPage from "./page";

const saveVersionMock = vi.mocked(saveVersion);
const closeMock = vi.mocked(closeEvent);

const CONFLICTS: Conflict[] = [
  {
    id: "c1",
    name: "Russian invasion of Ukraine",
    wikidata_id: "Q110999040",
    start_year: 2022,
    end_year: null,
    is_ongoing: true,
    tier: "major",
  },
];

const MEDIA = {
  id: "m1",
  role: "source" as const,
  storage_url: "/local-storage/evidence.jpg",
  kind: "image" as const,
  sha256: "0".repeat(64),
};

function detectionFixture(
  id: string,
  title: string,
  overrides: Partial<EventDetail> = {},
): EventDetail {
  return eventDetail(id, title, {
    status: "detected",
    version_no: 0,
    detected_from_url: "https://x.com/analyst/status/1",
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

function rail() {
  return screen.getByRole("complementary", { name: "Detection queue" });
}

beforeEach(() => {
  replace.mockClear();
  refetchQueue.mockClear();
  refreshCount.mockClear();
  lastPaths = [];
  queryId = null;
  queueError = null;
  apiFetch.mockResolvedValue([]);
  saveVersionMock.mockReset();
  closeMock.mockReset();
  queueItems = [
    detectionFixture("d1", "Strike near Bakhmut"),
    detectionFixture("d2", "Convoy north of El Fasher"),
    detectionFixture("d3", "Bridge span over Oskil", { proof: "<p></p>" }),
  ];
  readyTotal = 2;
  incompleteTotal = 1;
});

describe("DetectionsPage review workspace", () => {
  it("opens the first detection directly in the edit form and syncs ?id via replace", async () => {
    render(<DetectionsPage />);

    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Strike near Bakhmut");
    expect(await screen.findByTestId("proof-editor")).toBeInTheDocument();
    expect(within(rail()).getByText("Detection 1 of 3")).toBeInTheDocument();
    expect(within(rail()).getByText("2 ready · 1 incomplete")).toBeInTheDocument();
    expect(within(rail()).getByRole("button", { name: "Strike near Bakhmut" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith("/profile/ana/detections?id=d1", {
        scroll: false,
      }),
    );
  });

  it("opens the exact detection named by ?id", () => {
    queryId = "d2";
    render(<DetectionsPage />);

    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
    expect(within(rail()).getByText("Detection 2 of 3")).toBeInTheDocument();
    expect(
      within(rail()).getByRole("button", { name: "Convoy north of El Fasher" }),
    ).toHaveAttribute("aria-current", "true");
    expect(replace).not.toHaveBeenCalled();
  });

  it("keeps the rail mounted while switching detections by click or Previous and Next", () => {
    render(<DetectionsPage />);
    const queue = rail();

    expect(within(queue).getByRole("button", { name: "Previous" })).toBeDisabled();
    fireEvent.click(within(queue).getByRole("button", { name: "Convoy north of El Fasher" }));

    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
    expect(replace).toHaveBeenCalledWith("/profile/ana/detections?id=d2", {
      scroll: false,
    });

    fireEvent.click(within(queue).getByRole("button", { name: "Next" }));
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Bridge span over Oskil");
    expect(within(queue).getByRole("button", { name: "Next" })).toBeDisabled();

    fireEvent.click(within(queue).getByRole("button", { name: "Previous" }));
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Convoy north of El Fasher");
  });

  it("refetches the filtered queue on readiness change and explains Ready and Incomplete", () => {
    render(<DetectionsPage />);
    const queue = rail();

    const help = within(queue).getByRole("button", {
      name: FIELD_HELP.detection_queue_filter.label,
    });
    fireEvent.focus(help);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("adds the conflict and publishes it");

    fireEvent.click(within(queue).getByRole("button", { name: "Ready" }));
    expect(lastPaths).toContain("/events/detections?page=1&per_page=100&readiness=ready");

    fireEvent.click(within(queue).getByRole("button", { name: "Incomplete" }));
    expect(lastPaths).toContain("/events/detections?page=1&per_page=100&readiness=incomplete");
  });

  it("advances to the next detection after publishing and refreshes the queue", async () => {
    saveVersionMock.mockResolvedValue(
      detectionFixture("d1", "Strike near Bakhmut", { status: "geolocated", version_no: 1 }),
    );
    render(<DetectionsPage />);

    // Pick the suggested conflict in one click and set the capture device.
    fireEvent.click(
      screen.getByRole("button", { name: "Add Russian invasion of Ukraine (2022-present)" }),
    );
    pickOption(/capture device$/, "Drone");

    fireEvent.click(screen.getByRole("button", { name: "Publish" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm" }));

    await waitFor(() => expect(saveVersionMock).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue(
        "Convoy north of El Fasher",
      ),
    );
    expect(replace).toHaveBeenCalledWith("/profile/ana/detections?id=d2", {
      scroll: false,
    });
    expect(refetchQueue).toHaveBeenCalledTimes(1);
    expect(refreshCount).toHaveBeenCalledTimes(1);
  });

  it("advances to the next detection after closing", async () => {
    closeMock.mockResolvedValue(detectionFixture("d1", "Strike near Bakhmut", { status: "closed" }));
    render(<DetectionsPage />);

    const actions = screen.getByRole("complementary", { name: "Actions" });
    fireEvent.click(within(actions).getByRole("button", { name: "Close this detection" }));
    const dialog = screen.getByRole("dialog", { name: "Close this detection" });
    fireEvent.change(within(dialog).getByLabelText(/Close reason/), {
      target: { value: "Duplicate." },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Close this detection" }));

    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue(
        "Convoy north of El Fasher",
      ),
    );
    expect(refetchQueue).toHaveBeenCalledTimes(1);
  });

  it("shows a clean empty state when the queue has no detections", () => {
    queueItems = [];
    readyTotal = 0;
    incompleteTotal = 0;
    render(<DetectionsPage />);

    expect(screen.getByText("Nothing left to review.")).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Detection queue" })).toBeNull();
  });

  it("states a failed queue read in the error banner", () => {
    queueError = { title: null, message: "Server error", fields: {} };
    render(<DetectionsPage />);

    expect(screen.getByRole("alert")).toHaveTextContent("Server error");
  });

  it("opens the phone queue sheet from the narrow bar and closes it on selection", () => {
    render(<DetectionsPage />);

    fireEvent.click(screen.getByRole("button", { name: "Queue" }));
    const sheet = screen.getByRole("dialog", { name: "Detection queue" });
    fireEvent.click(within(sheet).getByRole("button", { name: "Bridge span over Oskil" }));

    expect(screen.queryByRole("dialog", { name: "Detection queue" })).toBeNull();
    expect(screen.getByRole("textbox", { name: /Title/ })).toHaveValue("Bridge span over Oskil");
  });
});
