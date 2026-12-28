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
  useAssistConfig: () => ({ enabled: true, refresh: vi.fn() }),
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
const retryLink = () => screen.queryByRole("link", { name: /Adjust & rerun|Adjust target|Retry with|Try again/ });

const READERS = [
  ["another analyst", () => signedInAs("reader")],
  ["an admin", () => signedInAs("root", { is_admin: true })],
] as const;

const RETRYABLE = [
  [{
    status: "succeeded",
    outcome: "area",
    result_summary: { area: { lat: 48, lng: -4, radius_m: 650 } },
  }, "Adjust & rerun"],
  [{ status: "succeeded", outcome: "none" }, "Adjust & rerun"],
  [{ status: "succeeded", outcome: "none", mode: "prove" }, "Adjust target"],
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

  it.each([
    [{
      status: "succeeded",
      outcome: "area",
      result_summary: { area: { lat: 48, lng: -4, radius_m: 650 } },
    }, "Adjust & rerun"],
    [{ status: "succeeded", outcome: "none" }, "Adjust & rerun"],
    [{ status: "succeeded", outcome: "none", mode: "prove" }, "Adjust target"],
  ] as const)("lets another signed-in analyst continue a public %o run", (overrides, name) => {
    useAuth.mockReturnValue(signedInAs("reader"));
    renderRun({ ...overrides, has_osa_archive: false });

    expect(screen.getByRole("link", { name })).toHaveAttribute("href", "/assist?from_run=run-1");
  });

  it.each([
    { status: "failed", outcome: null },
    { status: "cancelled", outcome: null },
  ] as const)("shows another analyst no retry action on a %o run", (overrides) => {
    useAuth.mockReturnValue(signedInAs("reader"));
    renderRun({ ...overrides, has_osa_archive: false });

    expect(retryLink()).toBeNull();
  });

  it.each(
    RETRYABLE.map(([overrides]) => ["a visitor", overrides, signedOut] as const),
  )("shows %s no retry action on a %o run", (_label, overrides, auth) => {
    useAuth.mockReturnValue(auth());
    renderRun({ ...overrides, has_osa_archive: false });

    expect(retryLink()).toBeNull();
  });
});

describe("AssistRunPage search notes", () => {
  const candidates = [
    { label: "North quay", lat: 48.39, lng: -4.48, status: "ruled_out" as const, reason: "The wall is straight." },
    { label: "East quay", lat: 48.38, lng: -4.47, status: null, reason: null },
  ];

  it("separates eliminated candidates on place", () => {
    renderRun({ outcome: "place", result_summary: { candidates } });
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

  it("renders unified search notes, 3-status places checked, programmatic footer, and single primary CTA", () => {
    useAuth.mockReturnValue(signedInAs("reader"));
    renderRun({
      outcome: "area",
      search_area: { kind: "circle", lat: 47.544, lng: 34.6372, radius_m: 200 },
      metrics: { imagery_layers: ["clarity.maptiles.arcgis.com", "mt1.google.com"], camera_heading_deg: 350 },
      result_summary: {
        area: { lat: 47.544, lng: 34.6375, radius_m: 90 },
        text: "Narrowed to a 90 m trench belt north of Enerhodar.",
        clues: ["Three 330 kV pylons match in order and spacing."],
        blocker: "Esri 2026-03-08 imagery lacks a 1:1 match.",
        next_check: "Compare with May 2026 imagery.",
        analyzed_clip: { start_s: 21, end_s: 24.8 },
        candidates: [
          {
            lat: 47.5441,
            lng: 34.6372,
            label: "Dugout near sand",
            status: "lead",
            reason: "Strongest fit along sightline.",
          },
          {
            lat: 47.5439,
            lng: 34.6374,
            label: "South-east dugout",
            status: "inconclusive",
            reason: "March imagery is too coarse to check.",
          },
          {
            lat: 47.5046,
            lng: 35.8418,
            label: "H-08 hedge crossing",
            status: "ruled_out",
            reason: "Continuous hedge contradicts clip.",
          },
        ],
      },
    });

    const findings = within(screen.getByRole("region", { name: "Assist output" }));
    expect(
      findings.getByRole("heading", { name: "Assist output · Not human-verified" }),
    ).toBeInTheDocument();
    expect(findings.getByText("Narrowed to a 90 m trench belt north of Enerhodar.")).toBeInTheDocument();
    expect(findings.getByText("Three 330 kV pylons match in order and spacing.")).toBeInTheDocument();
    expect(findings.getByText(/Esri 2026-03-08 imagery lacks a 1:1 match\./)).toBeInTheDocument();
    expect(findings.getByText("Imagery: Esri Clarity, Google")).toBeInTheDocument();
    expect(findings.getByText("Camera bearing: ~350°")).toBeInTheDocument();

    const nextStep = within(screen.getByRole("region", { name: "Next step" }));
    expect(nextStep.getByText("Compare with May 2026 imagery.")).toBeInTheDocument();

    const places = within(screen.getByRole("region", { name: "Places checked" }));
    expect(places.getByText("Lead")).toBeInTheDocument();
    expect(places.getByText("Inconclusive")).toBeInTheDocument();
    expect(places.getByText("Ruled out")).toBeInTheDocument();
    expect(places.queryByRole("link", { name: /Build proof|Geolocate/ })).toBeNull();

    const actions = within(screen.getByRole("complementary", { name: "Actions" }));
    expect(actions.getByRole("link", { name: "Adjust & rerun" })).toHaveAttribute(
      "href",
      "/assist?from_run=run-1&clip_start=21&clip_end=24.8",
    );

    const submittedInput = screen.getByRole("region", { name: "Submitted input" });
    expect(submittedInput).toHaveTextContent("Analyzed clip");
    expect(submittedInput).toHaveTextContent("0:21");

    const inputArea = screen.getByRole("region", { name: "Search area" });
    expect(inputArea).toHaveTextContent("200 m");

    const area = findings.getByRole("region", { name: "Suggested search area" });
    expect(area).toHaveTextContent("90 m");
    expect(area).toHaveTextContent("narrowed from 200 m");
    expect(within(area).queryByRole("link")).toBeNull();
    expect(area).not.toHaveTextContent("Coordinates");
  });

  it("folds ruled-out items beyond 3 in geolocate mode", () => {
    renderRun({
      outcome: "none",
      result_summary: {
        text: "No match found.",
        candidates: [
          { lat: 1, lng: 1, label: "Site 1", status: "ruled_out", reason: "Mismatch 1" },
          { lat: 2, lng: 2, label: "Site 2", status: "ruled_out", reason: "Mismatch 2" },
          { lat: 3, lng: 3, label: "Site 3", status: "ruled_out", reason: "Mismatch 3" },
          { lat: 4, lng: 4, label: "Site 4", status: "ruled_out", reason: "Mismatch 4" },
        ],
      },
    });
    expect(screen.getByText("Site 3")).toBeInTheDocument();
    expect(screen.queryByText("Site 4")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show 1 more" }));
    expect(screen.getByText("Site 4")).toBeInTheDocument();
  });

  it("shows a previous proof run with a circle as unverified", () => {
    renderRun({
      mode: "prove",
      outcome: "area",
      result_summary: { area: { lat: 48, lng: -4, radius_m: 650 }, text: "No visual match." },
    });
    expect(screen.getByText("No match")).toBeInTheDocument();
    expect(screen.getByText("No visual match.")).toBeInTheDocument();
    expect(screen.queryByText("Suggested search area")).toBeNull();
  });

  it("renders identified shots with prefilled relaunch links on multiple_locations runs", () => {
    useAuth.mockReturnValue(signedInAs("ana"));
    renderRun({
      outcome: "multiple_locations",
      source_media: [
        { kind: "video", url: "/part1.mp4" },
        { kind: "image", url: "/part2.jpg" },
      ],
      result_summary: {
        text: "Two unrelated scenes detected.",
        blocker: "No shared landmark links the two scenes.",
        shots: [
          { label: "Daytime strike", media_index: 0, start_s: 0, end_s: 14.5 },
          { label: "Street photo", media_index: 1 },
        ],
      },
    });
    expect(screen.getAllByText("Multiple locations").length).toBeGreaterThanOrEqual(2);
    const shots = within(screen.getByRole("region", { name: "Identified shots" }));
    expect(shots.getByText("File 1")).toBeInTheDocument();
    expect(shots.getByText("File 2")).toBeInTheDocument();
    expect(shots.getByRole("link", { name: "Geolocate clip" })).toHaveAttribute(
      "href",
      "/assist?mode=geolocate&from_run=run-1&clip_start=0&clip_end=14.5&media_index=0",
    );
    expect(shots.getByRole("link", { name: "Geolocate file" })).toHaveAttribute(
      "href",
      "/assist?mode=geolocate&from_run=run-1&media_index=1",
    );
  });
});

describe("AssistRunPage report and takedown", () => {
  it.each([
    ["another analyst", () => signedInAs("reader"), ["Copy link", "Report", "Adjust & rerun"]],
    ["a visitor", signedOut, ["Copy link", "Report"]],
  ] as const)("offers %s Copy link then Report", (_label, auth, expected) => {
    useAuth.mockReturnValue(auth());
    renderRun({ status: "succeeded", outcome: "none", has_osa_archive: false });

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map(
        (el) => el.getAttribute("aria-label") ?? el.textContent?.trim(),
      ),
    ).toEqual(expected);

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
