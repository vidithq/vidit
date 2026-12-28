import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  assistActiveStepIndex,
  assistConfigPath,
  assistProgressSteps,
  assistQuotaRemaining,
  assistRunDisplayTitle,
  assistRunDraftPath,
  assistRunOsaPath,
  assistRunPath,
  assistRunsPath,
  assistShotsPath,
  assistStatusBadge,
  createAssistRun,
  detectAssistShots,
  formatAssistDuration,
  formatQuotaResetUtc,
  formatClip,
  formatShotRangeLabel,
  formatTimecode,
  handoffAssistRunToSubmit,
  mergePostTextWithContext,
  type AssistRunCreate,
} from "./assist";
import { assistHref, assistRunHref } from "./routes";

const apiMocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  apiSend: vi.fn(),
}));
const handoffMocks = vi.hoisted(() => ({
  setSubmitHandoff: vi.fn(),
  stageOsaEventToDraft: vi.fn(),
  stageOsaSourcesToDraft: vi.fn(),
}));
const parserMocks = vi.hoisted(() => ({
  parseOsaFile: vi.fn(),
  matchEventConflicts: vi.fn((ev: unknown) => ev),
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    apiFetch: apiMocks.apiFetch,
    apiSend: apiMocks.apiSend,
  };
});
vi.mock("./osaHandoff", () => handoffMocks);
vi.mock("./osaParser", () => parserMocks);

beforeEach(() => {
  apiMocks.apiFetch.mockReset();
  apiMocks.apiSend.mockReset();
  handoffMocks.setSubmitHandoff.mockReset();
  handoffMocks.stageOsaEventToDraft.mockReset();
  handoffMocks.stageOsaSourcesToDraft.mockReset();
  parserMocks.parseOsaFile.mockReset();
  parserMocks.matchEventConflicts.mockClear();
});

describe("assist paths and routes", () => {
  it("builds API paths and frontend hrefs cleanly", () => {
    expect(assistConfigPath()).toBe("/assist/config");
    expect(assistRunsPath()).toBe("/assist/runs");
    expect(assistRunsPath({ author: "ana", limit: 5, offset: 10 })).toBe(
      "/assist/runs?author=ana&limit=5&offset=10",
    );
    expect(assistShotsPath()).toBe("/assist/shots");
    expect(assistRunPath("run-1")).toBe("/assist/runs/run-1");
    expect(assistRunOsaPath("run-1")).toBe("/assist/runs/run-1/osa");
    expect(assistRunDraftPath("run-1")).toBe("/assist/runs/run-1/draft");
    expect(assistHref()).toBe("/assist");
    expect(assistHref({ fromRun: "run-99" })).toBe("/assist?from_run=run-99");
    expect(
      assistHref({
        mode: "geolocate",
        lat: 48.5,
        lng: 37.8,
        radiusM: 1200,
        sourceUrl: "https://x.com/a/status/1",
      }),
    ).toBe(
      "/assist?mode=geolocate&lat=48.5&lng=37.8&radius_m=1200&source_url=https%3A%2F%2Fx.com%2Fa%2Fstatus%2F1",
    );
    expect(assistRunHref("550e8400-e29b-41d4-a716-446655440000")).toBe(
      "/assist/550e8400-e29b-41d4-a716-446655440000",
    );
    expect(assistRunHref("550e8400-e29b-41d4-a716-446655440000", { reused: true })).toBe(
      "/assist/550e8400-e29b-41d4-a716-446655440000?reused=1",
    );
    expect(
      assistRunHref("550e8400-e29b-41d4-a716-446655440000", {
        relatedRunId: "run-0",
        relatedDiffs: ["clips", "context"],
      }),
    ).toBe("/assist/550e8400-e29b-41d4-a716-446655440000?related=run-0&diff=clips%2Ccontext");
  });
});

describe("assist display and parsing helpers", () => {
  it("maps status and outcome to approved badge labels and tones", () => {
    expect(assistStatusBadge("succeeded", "place")).toMatchObject({
      label: "Place found",
      tone: "accent",
    });
    expect(assistStatusBadge("succeeded", "area")).toMatchObject({
      label: "Search lead",
      tone: "neutral",
    });
    expect(assistStatusBadge("succeeded", "multiple_locations")).toMatchObject({
      label: "Multiple locations",
      tone: "warning",
    });
    expect(assistStatusBadge("succeeded", "none")).toMatchObject({
      label: "Not found",
      tone: "neutral",
    });
    expect(assistStatusBadge("succeeded", "none", "geolocate", true)).toMatchObject({
      label: "No proof",
      tone: "neutral",
    });
    expect(assistStatusBadge("succeeded", "place", "prove")).toMatchObject({
      label: "Proof built",
      tone: "accent",
    });
    expect(assistStatusBadge("succeeded", "area", "prove").label).toBe("No match");
    expect(assistStatusBadge("succeeded", "none", "prove")).toMatchObject({
      label: "No match",
      tone: "neutral",
    });
    expect(assistStatusBadge("running", null)).toMatchObject({
      label: "Running",
      tone: "secondary",
    });
    expect(assistStatusBadge("queued", null)).toMatchObject({
      label: "Queued",
      tone: "neutral",
    });
    expect(assistStatusBadge("failed", null)).toMatchObject({
      label: "Failed",
      tone: "danger",
    });
    expect(assistStatusBadge("cancelled", null)).toMatchObject({
      label: "Cancelled",
      tone: "neutral",
    });
    expect(assistStatusBadge("succeeded", "multiple_locations").hint).toBeTruthy();
  });

  it("formats durations, quota resets, and titles", () => {
    expect(formatAssistDuration(42)).toBe("42s");
    expect(formatAssistDuration(120)).toBe("2m");
    expect(formatAssistDuration(252)).toBe("4m 12s");
    expect(formatAssistDuration(3660)).toBe("1h 1m");
    expect(formatAssistDuration(null)).toBeNull();

    expect(formatQuotaResetUtc("2026-04-02T00:00:00Z")).toBe("00:00 UTC");
    expect(formatQuotaResetUtc(null)).toBe("00:00 UTC");

    expect(
      assistRunDisplayTitle({ title: "Bridge strike", mode: "geolocate", source_url: null }),
    ).toBe("Bridge strike");
    expect(
      assistRunDisplayTitle({
        title: null,
        mode: "geolocate",
        source_url: "https://x.com/user/status/123",
      }),
    ).toBe("x.com");
    expect(assistRunDisplayTitle({ title: null, mode: "prove", source_url: null })).toBe(
      "Proof run",
    );
  });

  it("computes remaining quota and active progress step", () => {
    const quota = {
      geolocate_used: 1,
      geolocate_limit: 3,
      prove_used: 2,
      prove_limit: 5,
      has_active_run: false,
      budget_exhausted: false,
      resets_at: "2026-04-02T00:00:00Z",
    };
    expect(assistQuotaRemaining(quota, "geolocate")).toBe(2);
    expect(assistQuotaRemaining(quota, "prove")).toBe(3);
    expect(assistProgressSteps("geolocate")).toEqual([
      "Prepare media",
      "Geolocate footage",
      "Compose visual proof",
      "Package result",
    ]);
    expect(assistProgressSteps("prove")[1]).toBe("Verify target location");
    expect(assistActiveStepIndex(null, "queued")).toBe(0);
    expect(assistActiveStepIndex("inspect", "running")).toBe(1);
    expect(assistActiveStepIndex("search_candidates", "running")).toBe(1);
    expect(assistActiveStepIndex("verify", "running")).toBe(1);
    expect(assistActiveStepIndex("build_proof", "running")).toBe(2);
    expect(assistActiveStepIndex("package", "running")).toBe(3);
    expect(assistActiveStepIndex(null, "succeeded")).toBe(4);
  });
});

describe("assist API calls and Submit handoff", () => {
  it("posts a run as JSON and reports whether an existing run was reused", async () => {
    apiMocks.apiSend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "r1" }), { status: 201 }),
    );
    const linkPayload: AssistRunCreate = {
      mode: "geolocate",
      upload_id: "u1",
      retry_from_run_id: null,
      retry_media_index: null,
      title: null,
      context: "Near river",
      search_area: null,
      target: null,
      clip_ranges: null,
    };

    const created = await createAssistRun(linkPayload);
    expect(created).toEqual({ run: { id: "r1" }, reused: false });
    expect(apiMocks.apiSend).toHaveBeenCalledWith("/assist/runs", {
      method: "POST",
      body: JSON.stringify(linkPayload),
    });

    apiMocks.apiSend.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "r1" }), { status: 200 }),
    );
    const reused = await createAssistRun(linkPayload);
    expect(reused).toEqual({ run: { id: "r1" }, reused: true });
  });

  it("downloads, parses, stages, and stores Submit handoff for a run", async () => {
    const revoke = vi.fn();
    const fakeEvent = { osaId: "e1", title: "Located bridge" };
    const fakeHandoff = { draft: { title: "Located bridge" }, label: "Loaded", warnings: [] };

    apiMocks.apiSend.mockResolvedValue(
      new Response(new Blob(["zipbytes"], { type: "application/zip" }), {
        headers: { "Content-Disposition": 'attachment; filename="assist-r1.osa.zip"' },
      }),
    );
    parserMocks.parseOsaFile.mockResolvedValue({
      kind: "single-event",
      fileName: "assist-r1.osa.zip",
      isZip: true,
      events: [fakeEvent],
      sources: [],
      cases: [],
      unattachedSources: [],
      revoke,
    });
    handoffMocks.stageOsaEventToDraft.mockResolvedValue(fakeHandoff);

    const result = await handoffAssistRunToSubmit("r1", { conflicts: [], tags: [] });

    expect(apiMocks.apiSend).toHaveBeenCalledWith("/assist/runs/r1/osa");
    expect(parserMocks.parseOsaFile).toHaveBeenCalledOnce();
    expect(handoffMocks.stageOsaEventToDraft).toHaveBeenCalledWith(fakeEvent, {
      fileName: "assist-r1.osa.zip",
      tags: [],
    });
    expect(handoffMocks.setSubmitHandoff).toHaveBeenCalledWith(fakeHandoff);
    expect(revoke).toHaveBeenCalledOnce();
    expect(result).toBe(fakeHandoff);
  });

  it("formats shot timecodes and posts /assist/shots", async () => {
    expect(formatTimecode(0)).toBe("0:00");
    expect(formatTimecode(4.2)).toBe("0:04");
    expect(formatTimecode(75)).toBe("1:15");
    expect(formatTimecode(3665)).toBe("1:01:05");
    expect(formatShotRangeLabel({ start_s: 0, end_s: 4.1 })).toBe("0:00 -> 0:04");
    expect(formatShotRangeLabel({ start_s: 0.1, end_s: 0.4 })).toBe("0.1s -> 0.4s");
    expect(formatClip({ start_s: 21, end_s: 59.97 })).toBe("0:21.0 -> 1:00.0");

    const shots = [
      { index: 1, start_s: 0, end_s: 4, duration_s: 4, thumbnail_url: "data:image/jpeg;base64,AA==" },
      { index: 2, start_s: 4, end_s: 9, duration_s: 5, thumbnail_url: "data:image/jpeg;base64,AA==" },
      { index: 3, start_s: 9, end_s: 14, duration_s: 5, thumbnail_url: "data:image/jpeg;base64,AA==" },
    ];
    apiMocks.apiFetch.mockResolvedValue({ duration_s: 14, shots });
    const res = await detectAssistShots({ upload_id: "u1" });
    expect(res.shots).toHaveLength(3);
    expect(apiMocks.apiFetch).toHaveBeenCalledWith("/assist/shots", {
      method: "POST",
      body: JSON.stringify({ upload_id: "u1" }),
      signal: undefined,
    });
  });

  it("merges extracted post text with a prefilled bot note without clobbering manual edits", () => {
    expect(mergePostTextWithContext("", "Post body", "")).toBe("Post body");
    expect(mergePostTextWithContext("near depot", "Post body", "near depot")).toBe(
      "Post body\n\nAnalyst note: near depot",
    );
    expect(mergePostTextWithContext("edited by user", "Post body", "near depot")).toBe(
      "edited by user",
    );
    const longPost = "P".repeat(3500);
    const merged = mergePostTextWithContext("keep this note", longPost, "keep this note");
    expect(merged.length).toBeLessThanOrEqual(3000);
    expect(merged.endsWith("\n\nAnalyst note: keep this note")).toBe(true);
  });

  it("preserves backend quota detail for monthly budget exhaustion", async () => {
    const { ApiError } = await import("./api");
    const { assistErrorMessage } = await import("./assist");
    const monthlyErr = new ApiError(
      "Monthly geolocation assist capacity has been reached. Try again next month.",
      429,
      "assist_quota_exceeded",
    );
    expect(assistErrorMessage(monthlyErr)).toBe(
      "Monthly geolocation assist capacity has been reached. Try again next month.",
    );
  });
});
