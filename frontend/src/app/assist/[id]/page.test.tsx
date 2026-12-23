import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { signedInAs, signedOut } from "@/test/auth";
import { authState, resetAuthStub, useAuth } from "@/test/authStub";
import { navState } from "@/test/navigationStub";
import { useApiResource } from "@/test/apiResourceStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => ({ refresh: vi.fn() }),
}));

vi.mock("@/lib/admin", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin")>()),
  setTakedown: vi.fn(),
}));

import { setTakedown } from "@/lib/admin";
import type { AssistRunRead } from "@/lib/assist";
import AssistRunPage from "./page";

const AUTHOR = "analyst";

function run(overrides: Partial<AssistRunRead> = {}): AssistRunRead {
  return {
    id: "run-1",
    mode: "geolocate",
    has_unverified_location: false,
    status: "succeeded",
    outcome: "place",
    title: null,
    stage: null,
    stage_detail: null,
    progress: null,
    source_kind: "link",
    source_id: null,
    source_url: "https://x.com/user/status/123",
    source_posted_at: null,
    source_media: [],
    thumbnail_url: null,
    context: null,
    search_area: null,
    target_lat: null,
    target_lng: null,
    result_summary: null,
    proof_image_url: null,
    has_osa_archive: true,
    can_cancel: false,
    steps: [],
    metrics: null,
    error_message: null,
    duration_s: 42,
    created_at: "2026-12-17T12:00:00Z",
    started_at: "2026-12-17T12:00:01Z",
    finished_at: "2026-12-17T12:00:43Z",
    author: { username: AUTHOR, avatar_url: null },
    published_event_id: null,
    ...overrides,
  };
}

function renderRun(overrides: Partial<AssistRunRead> = {}) {
  const refetch = vi.fn();
  useApiResource.mockReturnValue({ data: run(overrides), error: null, refetch });
  render(<AssistRunPage />);
  return refetch;
}

const draftLink = () => screen.queryByRole("link", { name: "Review draft" });
const createDraft = () => screen.queryByRole("button", { name: "Create draft" });
const openInSubmit = () => screen.queryByRole("button", { name: "Open in Submit" });
const retryLink = () => screen.queryByRole("link", { name: /Retry with|Try again/ });

const READERS = [
  ["another analyst", () => signedInAs("reader")],
  ["an admin", () => signedInAs("root", { is_admin: true })],
] as const;

const RETRYABLE = [
  [{
    status: "succeeded",
    outcome: "area",
    result_summary: { area: { lat: 48, lng: -4, radius_m: 650 } },
  }, "Retry with this area"],
  [{ status: "succeeded", outcome: "none" }, "Try again"],
  [{ status: "succeeded", outcome: "none", mode: "prove" }, "Retry with adjusted target"],
  [{ status: "failed", outcome: null }, "Try again"],
  [{ status: "cancelled", outcome: null }, "Try again"],
] as const;

beforeEach(() => {
  vi.clearAllMocks();
  resetAuthStub();
  navState.params = { id: "run-1" };
  navState.search = "";
});

describe("AssistRunPage actions", () => {
  it("gives the author the draft of a place run", () => {
    useAuth.mockReturnValue(signedInAs(AUTHOR));
    renderRun({ published_event_id: "ev-1" });

    expect(draftLink()).toHaveAttribute("href", "/events/ev-1/edit");
    expect(openInSubmit()).toBeNull();
  });

  it("lets the author create the draft when the run has none", () => {
    useAuth.mockReturnValue(signedInAs(AUTHOR));
    renderRun();

    expect(createDraft()).toBeInTheDocument();
    expect(draftLink()).toBeNull();
  });

  it.each(READERS)("gives %s Open in Submit and no draft action", (_label, auth) => {
    useAuth.mockReturnValue(auth());
    renderRun({ published_event_id: "ev-1" });

    expect(openInSubmit()).toBeInTheDocument();
    expect(draftLink()).toBeNull();
    expect(createDraft()).toBeNull();
  });

  it.each(RETRYABLE)("lets the author retry a %o run", (overrides, name) => {
    useAuth.mockReturnValue(signedInAs(AUTHOR));
    renderRun({ ...overrides, has_osa_archive: false });

    expect(screen.getByRole("link", { name })).toHaveAttribute("href", "/assist?from_run=run-1");
  });

  it.each(
    [...READERS, ["a visitor", signedOut] as const].flatMap(([label, auth]) =>
      RETRYABLE.map(([overrides]) => [label, overrides, auth] as const),
    ),
  )("shows %s no retry action on a %o run", (_label, overrides, auth) => {
    useAuth.mockReturnValue(auth());
    renderRun({ ...overrides, has_osa_archive: false });

    expect(retryLink()).toBeNull();
  });
});

describe("AssistRunPage search notes", () => {
  const candidates = [
    { label: "North quay", lat: 48.39, lng: -4.48, rejection_reason: "The wall is straight." },
    { label: "East quay", lat: 48.38, lng: -4.47 },
  ];

  it.each(["area", "none", "place"] as const)("separates eliminated candidates on %s", (outcome) => {
    renderRun({ outcome, result_summary: { candidates } });
    const ruledOut = within(screen.getByRole("region", { name: "Ruled out" }));
    expect(ruledOut.getByText("North quay")).toBeInTheDocument();
    expect(ruledOut.getByText("The wall is straight.")).toBeInTheDocument();
    expect(ruledOut.queryByText("East quay")).toBeNull();
    expect(screen.getByRole("region", { name: "Candidates considered" })).toHaveTextContent(
      "East quay",
    );
  });

  it("explains where to search next without offering the centre as a location", () => {
    renderRun({
      outcome: "area",
      result_summary: {
        area: { lat: 48, lng: -4, radius_m: 650 },
        text: "Two slipways match the video.",
        next_check: "Compare crane shadows.",
      },
    });
    expect(screen.getByText("Two slipways match the video.")).toBeInTheDocument();
    expect(screen.getByText(/Compare crane shadows/)).toBeInTheDocument();
    const area = screen.getByRole("region", { name: "Suggested search area" });
    expect(area).toHaveTextContent("650 m");
    expect(area).not.toHaveTextContent("Coordinates");
    expect(screen.queryByText("Ruled out")).toBeNull();
  });

  it("shows a previous proof run with a circle as unverified", () => {
    renderRun({
      mode: "prove",
      outcome: "area",
      result_summary: { area: { lat: 48, lng: -4, radius_m: 650 }, text: "No visual match." },
    });
    expect(screen.getByText("Unverified")).toBeInTheDocument();
    expect(screen.getByText("No visual match.")).toBeInTheDocument();
    expect(screen.queryByText("Suggested search area")).toBeNull();
  });
});

describe("AssistRunPage report and takedown", () => {
  it.each([
    ["another analyst", () => signedInAs("reader")],
    ["a visitor", signedOut],
  ] as const)("offers %s Copy link then Report", (_label, auth) => {
    useAuth.mockReturnValue(auth());
    renderRun({ status: "succeeded", outcome: "none", has_osa_archive: false });

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["Copy link", "Report"]);

    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    expect(screen.getByRole("dialog", { name: "Report this assist run" })).toBeInTheDocument();
  });

  it("offers the author no Report and no takedown", () => {
    useAuth.mockReturnValue(signedInAs(AUTHOR));
    renderRun();

    expect(screen.getByRole("button", { name: "Copy link" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Report" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Withhold the assist run" })).toBeNull();
  });

  it("lets an admin withhold the run on the second click", async () => {
    authState.isAdmin = true;
    useAuth.mockReturnValue(signedInAs("mod", { is_admin: true }));
    vi.mocked(setTakedown).mockResolvedValue({
      assist_run_id: "run-1",
      hidden_at: "2026-12-20T00:00:00Z",
    });
    const refetch = renderRun();

    fireEvent.click(screen.getByRole("button", { name: "Withhold the assist run" }));
    expect(setTakedown).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm withhold the assist run" }));
    await waitFor(() => expect(setTakedown).toHaveBeenCalledWith("assist_run", "run-1", true));
    await waitFor(() => expect(refetch).toHaveBeenCalled());
  });

  it("shows an admin the withheld banner and Restore", async () => {
    authState.isAdmin = true;
    useAuth.mockReturnValue(signedInAs("mod", { is_admin: true }));
    vi.mocked(setTakedown).mockResolvedValue({ assist_run_id: "run-1", hidden_at: null });
    renderRun({ hidden_at: "2026-12-20T00:00:00Z" });

    expect(
      screen.getByText(/Only admins read this assist run until it is restored/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restore the assist run" }));
    await waitFor(() => expect(setTakedown).toHaveBeenCalledWith("assist_run", "run-1", false));
  });
});

describe("AssistRunPage reused and same-source notices", () => {
  it("distinguishes own vs another analyst's active reused run", () => {
    navState.search = "reused=1";
    useAuth.mockReturnValue(signedInAs("reader"));
    renderRun({ status: "running", outcome: null, has_osa_archive: false });

    expect(
      screen.getByText(
        `An identical run by @${AUTHOR} is already in progress. Your daily quota was not used.`,
      ),
    ).toBeInTheDocument();
  });

  it("tells the author when redirected to their own verified run", () => {
    navState.search = "reused=1";
    useAuth.mockReturnValue(signedInAs(AUTHOR));
    renderRun({ status: "succeeded", outcome: "place" });

    expect(
      screen.getByText(
        "You already have a verified run for this input. Your daily quota was not used.",
      ),
    ).toBeInTheDocument();
  });

  it("shows a same-source warning naming what differs and linking the existing run", () => {
    navState.search = "related=run-0&diff=clips,context";
    useAuth.mockReturnValue(signedInAs("reader"));
    const current = run({
      id: "run-1",
      status: "running",
      outcome: null,
      has_osa_archive: false,
      author: { username: "reader", avatar_url: null },
    });
    const existing = run({
      id: "run-0",
      status: "running",
      outcome: null,
      has_osa_archive: false,
      author: { username: AUTHOR, avatar_url: null },
    });
    useApiResource.mockImplementation((path) => ({
      data: path === "/assist/runs/run-0" ? existing : current,
      error: null,
      refetch: vi.fn(),
    }));
    render(<AssistRunPage />);

    expect(
      screen.getByText(
        new RegExp(
          `This run uses different clips and context from @${AUTHOR}'s run already in progress on this source\\.`,
        ),
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View existing run" })).toHaveAttribute(
      "href",
      "/assist/run-0",
    );
  });

  it("omits the reused notice when not redirected or when the run failed", () => {
    renderRun({ status: "running", outcome: null, has_osa_archive: false });
    expect(screen.queryByText(/Your daily quota was not used/)).toBeNull();

    navState.search = "reused=1";
    renderRun({ status: "failed", outcome: null, has_osa_archive: false });
    expect(screen.queryByText(/Your daily quota was not used/)).toBeNull();
  });
});
