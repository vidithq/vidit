import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { signedInAs, signedOut } from "@/test/auth";
import { resetAuthStub, useAuth } from "@/test/authStub";
import { navState } from "@/test/navigationStub";
import { useApiResource } from "@/test/apiResourceStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => ({ refresh: vi.fn() }),
}));

import type { AssistRunRead } from "@/lib/assist";
import AssistRunPage from "./page";

const AUTHOR = "analyst";

function run(overrides: Partial<AssistRunRead> = {}): AssistRunRead {
  return {
    id: "run-1",
    mode: "geolocate",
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
  useApiResource.mockReturnValue({ data: run(overrides), error: null, refetch: vi.fn() });
  render(<AssistRunPage />);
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
  [{ status: "succeeded", outcome: "area" }, "Retry with narrower area"],
  [{ status: "succeeded", outcome: "none", mode: "prove" }, "Retry with adjusted target"],
  [{ status: "failed", outcome: null }, "Try again"],
  [{ status: "cancelled", outcome: null }, "Try again"],
] as const;

beforeEach(() => {
  vi.clearAllMocks();
  resetAuthStub();
  navState.params = { id: "run-1" };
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
