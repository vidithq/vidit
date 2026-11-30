import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { useEventActions, type ActionSurface } from "./useEventActions";
import type { Approval } from "@/lib/approvals";
import type { EventDetail, EventStatus } from "@/types";
import { apiFetch } from "@/test/apiStub";
import { eventDetail } from "@/test/eventDetail";

type Viewer = { id: string; username: string } | null;
type BeforeClosedStatus = NonNullable<EventDetail["before_closed_status"]>;

const mocks = vi.hoisted(() => ({
  approvals: [] as unknown[],
}));
vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

const CO_GEOLOCATOR = { id: "u2", username: "bo" };
const ANALYST = { id: "u3", username: "cy" };

beforeEach(() => {
  mocks.approvals = [];
  authState.user = userRow(ANA);
  apiFetch.mockImplementation((path: string) =>
    Promise.resolve(
      path === "/events/e1/approvals?all_versions=true"
        ? {
            items: mocks.approvals,
            // What the server says: signed in and outside the credit.
            viewer_can_approve:
              authState.user !== null && ![ANA.id, CO_GEOLOCATOR.id].includes(authState.user.id),
            eligible_organizations: [],
            viewer_can_request_approval:
              authState.user !== null && [ANA.id, CO_GEOLOCATOR.id].includes(authState.user.id),
          }
        : [],
    ),
  );
});

function eventFixture(
  status: EventStatus,
  beforeClosedStatus: BeforeClosedStatus | null = null,
  versionNo = 1,
): EventDetail {
  return eventDetail("e1", "Strike near Bakhmut", {
    status,
    version_no: versionNo,
    before_closed_status: beforeClosedStatus,
    geolocated_at: null,
    geolocators: status === "geolocated" ? [ANA, CO_GEOLOCATOR] : [],
  });
}

function Harness({
  status,
  surface,
  beforeClosedStatus = null,
  versionNo = 1,
}: {
  status: EventStatus;
  surface: ActionSurface;
  beforeClosedStatus?: BeforeClosedStatus | null;
  versionNo?: number;
}) {
  const { panels, actions } = useEventActions({
    event: eventFixture(status, beforeClosedStatus, versionNo),
    surface,
  });
  return (
    <>
      {actions?.pinned}
      {actions?.below}
      {panels}
    </>
  );
}

function renderAs(viewer: Viewer, props: Parameters<typeof Harness>[0]) {
  authState.user = viewer ? userRow(viewer) : null;
  return render(<Harness {...props} />);
}

const row = () => screen.getByRole("group", { name: "Event actions" });

/** Waits until the approvals the event page reads have landed. */
const approvalsRead = () =>
  waitFor(() =>
    expect(apiFetch).toHaveBeenCalledWith(
      "/events/e1/approvals?all_versions=true",
      expect.anything(),
    ),
  );

const stamp = (id: string, username: string, over: Partial<Approval> = {}): Approval => ({
  id,
  version_no: 1,
  reviewer: { id: `r-${id}`, username },
  created_at: "2026-10-15T09:00:00Z",
  current: true,
  organization: null,
  ...over,
});

/** Geolocate's `?`, which follows it in the row. */
const HELP = "What does Geolocate do?";

/** The row of controls, buttons and links, left to right, by accessible name. */
const rowControls = () =>
  [...row().querySelectorAll<HTMLElement>("button, a")].map(
    (el) => el.getAttribute("aria-label") ?? el.textContent,
  );

const openMoreActions = () => {
  const trigger = within(row()).getByRole("button", { name: "More actions" });
  fireEvent.click(trigger);
  return screen.getByRole("dialog", { name: "More actions" });
};

describe("the event actions per reader", () => {
  it("keeps primary controls in the bar and groups secondary actions under More actions for the owner", async () => {
    renderAs(ANA, { status: "geolocated", surface: "event" });
    await approvalsRead();
    expect(rowControls()).toEqual([
      "v1: choose a version",
      "Edit",
      "Share",
      "More actions",
    ]);
    expect(within(row()).getByRole("link", { name: "Edit" })).toHaveAttribute(
      "href",
      "/events/e1/edit",
    );
    const menu = openMoreActions();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((el) => el.textContent),
    ).toEqual([
      "Add to case",
      "Link site",
      "Request approval",
      "Export OSA (.osa.json)",
      "Export OSA (.osa.zip)",
    ]);
  });

  // Approving starts from the approvals under the row, after reading the record.
  it("gives an analyst who may approve version, Share, More actions, then Approve in the same row", async () => {
    renderAs(ANALYST, { status: "geolocated", surface: "event" });
    expect(await within(row()).findByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(rowControls()).toEqual([
      "v1: choose a version",
      "Share",
      "More actions",
      "Approve",
      "What is an approval?",
    ]);
    const menu = openMoreActions();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((el) => el.textContent),
    ).toEqual([
      "Export OSA (.osa.json)",
      "Export OSA (.osa.zip)",
      "Report",
    ]);
    // No stamp yet, so nothing reads under the row.
    expect(screen.queryByRole("region", { name: "Approvals" })).toBeNull();
  });

  // Credit only: a co-geolocator shelves the row and reads its geolocators (where they leave),
  // and never edits, closes or approves it.
  it("gives a co-geolocator Add to case, Geolocators, Request approval, Export and Report inside More actions", async () => {
    renderAs(CO_GEOLOCATOR, { status: "geolocated", surface: "event" });
    await approvalsRead();
    expect(rowControls()).toEqual([
      "v1: choose a version",
      "Share",
      "More actions",
    ]);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    const menu = openMoreActions();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((el) => el.textContent),
    ).toEqual([
      "Add to case",
      "Geolocators",
      "Request approval",
      "Export OSA (.osa.json)",
      "Export OSA (.osa.zip)",
      "Report",
    ]);
  });

  it("gives a signed-out reader version, Share, and More actions with Export and Report", async () => {
    renderAs(null, { status: "geolocated", surface: "event" });
    await approvalsRead();
    expect(rowControls()).toEqual(["v1: choose a version", "Share", "More actions"]);
    const menu = openMoreActions();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((el) => el.textContent),
    ).toEqual([
      "Export OSA (.osa.json)",
      "Export OSA (.osa.zip)",
      "Report",
    ]);
  });

  it("omits Export options from More actions when the event lacks coordinates or sources", () => {
    function Custom({ overrides }: { overrides: Partial<EventDetail> }) {
      const { actions } = useEventActions({
        event: { ...eventFixture("geolocated"), ...overrides },
        surface: "event",
      });
      return <>{actions?.pinned}</>;
    }
    authState.user = userRow(ANA);
    const { rerender } = render(<Custom overrides={{ coords: null }} />);
    const menu1 = openMoreActions();
    expect(within(menu1).queryByRole("button", { name: /Export OSA/ })).toBeNull();
    fireEvent.keyDown(menu1, { key: "Escape" });

    rerender(<Custom overrides={{ sources: [] }} />);
    const menu2 = openMoreActions();
    expect(within(menu2).queryByRole("button", { name: /Export OSA/ })).toBeNull();
  });

  it("carries no close, no stamps and no approve control in the row", async () => {
    mocks.approvals = [stamp("a1", "maya")];
    renderAs(ANA, { status: "geolocated", surface: "event" });
    await screen.findByRole("link", { name: /^maya approved/ });
    expect(within(row()).queryByRole("button", { name: /^Close/ })).toBeNull();
    expect(within(row()).queryByRole("list", { name: "Approved by" })).toBeNull();
    expect(within(row()).queryByRole("button", { name: /^Approve\b/ })).toBeNull();
  });
});

describe("the owner's edit", () => {
  it.each<EventStatus>(["requested", "detected", "geolocated"])(
    "leads the owner of a %s row to the edit page, where they also close it",
    (status) => {
      renderAs(ANA, { status, surface: "event" });
      expect(within(row()).getByRole("link", { name: "Edit" })).toHaveAttribute(
        "href",
        "/events/e1/edit",
      );
    },
  );

  it("offers no edit on a closed row", () => {
    renderAs(ANA, { status: "closed", surface: "event", beforeClosedStatus: "geolocated" });
    expect(within(row()).queryByRole("link", { name: "Edit" })).toBeNull();
  });

  it("gives the asker Edit and Share only, omitting More actions when no secondary action exists", () => {
    renderAs(ANA, { status: "requested", surface: "request" });
    expect(rowControls()).toEqual(["Edit", "Share"]);
    expect(within(row()).getByRole("link", { name: "Edit" })).toHaveAttribute(
      "href",
      "/events/e1/edit",
    );
    expect(screen.queryByRole("heading", { name: "Actions" })).toBeNull();
    expect(row().closest("section")).toBeNull();
  });

  it("shows a visitor Share, More actions, then Geolocate on the request page", () => {
    renderAs(ANALYST, { status: "requested", surface: "request" });
    expect(rowControls()).toEqual(["Share", "More actions", "Geolocate", HELP]);
    expect(within(row()).getByRole("link", { name: "Geolocate" })).toHaveAttribute(
      "href",
      "/events/e1/edit",
    );
    const menu = openMoreActions();
    expect(
      within(menu)
        .getAllByRole("button")
        .map((el) => el.textContent),
    ).toEqual(["Report"]);
  });

  it("arms a detected row's share with its caveat rather than sharing at once", () => {
    renderAs(ANALYST, { status: "detected", surface: "event" });
    fireEvent.click(within(row()).getByRole("button", { name: "Share" }));
    expect(screen.getByText("Draft and may still change. Click again to share.")).toBeVisible();
  });

  it("gives a closed request Share and More actions, and no Geolocate", () => {
    renderAs(ANALYST, { status: "closed", surface: "request", beforeClosedStatus: "requested" });
    expect(screen.queryByRole("link", { name: "Geolocate" })).toBeNull();
    expect(rowControls()).toEqual(["Share", "More actions"]);
  });

  // Destruction is admin-only, so no surface and no status shows a delete.
  it.each<EventStatus>(["requested", "detected", "geolocated", "closed"])(
    "offers no delete for a %s row on either detail surface",
    (status) => {
      for (const surface of ["event", "request"] as const) {
        const { unmount } = renderAs(ANA, { status, surface });
        expect(screen.queryByRole("button", { name: /delete/i })).toBeNull();
        unmount();
      }
    },
  );
});

describe("panels the row opens", () => {
  it("transitions to Add to case inside More actions, navigates back, and resets on close", async () => {
    renderAs(ANA, { status: "geolocated", surface: "event" });
    const toggle = within(row()).getByRole("button", { name: "More actions" });
    fireEvent.click(toggle);
    const popover = screen.getByRole("dialog", { name: "More actions" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(popover).toHaveFocus();
    // Portaled out of the page flow, so opening it moves nothing.
    expect(row().contains(popover)).toBe(false);

    fireEvent.click(within(popover).getByRole("button", { name: "Add to case" }));
    expect(within(popover).getByRole("heading", { name: "Add to case" })).toBeInTheDocument();

    fireEvent.click(within(popover).getByRole("button", { name: "More actions" }));
    expect(within(popover).getByRole("button", { name: "Add to case" })).toBeInTheDocument();

    fireEvent.click(within(popover).getByRole("button", { name: "Add to case" }));
    fireEvent.keyDown(popover, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "More actions" })).toBeNull();
    expect(toggle).toHaveFocus();

    // Reopening starts back at the root menu.
    fireEvent.click(toggle);
    expect(
      within(screen.getByRole("dialog", { name: "More actions" })).getByRole("button", {
        name: "Add to case",
      }),
    ).toBeInTheDocument();
  });

  it("closes the More actions popover on an outside click", () => {
    renderAs(ANA, { status: "geolocated", surface: "event" });
    openMoreActions();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("dialog", { name: "More actions" })).toBeNull();
  });

  it("opens the geolocators sub-panel for a co-geolocator, where they leave and nothing more", async () => {
    renderAs(CO_GEOLOCATOR, { status: "geolocated", surface: "event" });
    const menu = openMoreActions();
    fireEvent.click(within(menu).getByRole("button", { name: "Geolocators" }));
    const panel = screen.getByRole("dialog", { name: "More actions" });
    expect(within(panel).getByRole("heading", { name: "Geolocators" })).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Remove" })).toBeNull();
    // Only the reader's own row leaves.
    expect(within(panel).getAllByRole("button", { name: "Leave" })).toHaveLength(1);

    fireEvent.click(within(panel).getByRole("button", { name: "Leave" }));
    // The first click arms in place and sends nothing.
    expect(apiFetch).not.toHaveBeenCalledWith("/events/e1/geolocators/bo", { method: "DELETE" });
    fireEvent.click(within(panel).getByRole("button", { name: "Confirm leave" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/events/e1/geolocators/bo", { method: "DELETE" }),
    );
  });

  it.each<EventStatus>(["requested", "detected"])(
    "offers no geolocators action on a %s row",
    (status) => {
      renderAs(CO_GEOLOCATOR, { status, surface: "event" });
      const menu = openMoreActions();
      expect(within(menu).queryByRole("button", { name: "Geolocators" })).toBeNull();
    },
  );

  it("opens the report form from More actions, signed out, and closes the menu", () => {
    renderAs(null, { status: "geolocated", surface: "event" });
    const menu = openMoreActions();
    fireEvent.click(within(menu).getByRole("button", { name: "Report" }));
    expect(screen.queryByRole("dialog", { name: "More actions" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Report this event" })).toBeInTheDocument();
  });

  it("says a withheld event is withheld, which only an admin reads", () => {
    function Withheld() {
      const { panels } = useEventActions({
        event: { ...eventFixture("geolocated"), hidden_at: "2026-10-28T09:30:00Z" },
        surface: "event",
      });
      return <>{panels}</>;
    }
    authState.user = userRow(ANA);
    render(<Withheld />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Withheld since 28 Oct 2026, 09:30 UTC. Only admins read this event until it is restored.",
    );
  });

  it("shows no withheld banner on a live event", () => {
    renderAs(ANA, { status: "geolocated", surface: "event" });
    expect(screen.queryByText(/Withheld since/)).toBeNull();
  });
});

describe("the version selector", () => {
  it("names the version on screen and lists every version newest first, then the history", () => {
    renderAs(null, { status: "geolocated", surface: "event", versionNo: 3 });
    const trigger = within(row()).getByRole("button", { name: "v3: choose a version" });
    expect(trigger).toHaveTextContent("v3");
    fireEvent.click(trigger);

    const items = within(screen.getByRole("menu", { name: "Versions" })).getAllByRole("menuitem");
    const name = (item: HTMLElement) => item.getAttribute("aria-label") ?? item.textContent;
    expect(items.map((item) => [name(item), item.getAttribute("href")])).toEqual([
      ["v3", "/events/e1"],
      ["v2", "/events/e1/v2"],
      ["v1", "/events/e1/v1"],
      ["History", "/events/e1/history"],
    ]);
    expect(items[3]).toHaveTextContent("");
    expect(items[0]).toHaveAttribute("aria-current", "page");
    expect(items[0]).toHaveFocus();
  });

  // A retraction keeps the record it took back, so its versions are what a reader most needs after one.
  it("stays on a retracted row", () => {
    renderAs(null, { status: "closed", surface: "event", beforeClosedStatus: "geolocated" });
    expect(within(row()).getByRole("button", { name: "v1: choose a version" })).toBeInTheDocument();
  });

  it.each<[EventStatus, BeforeClosedStatus | null]>([
    ["requested", null],
    ["detected", null],
    ["closed", "requested"],
    ["closed", "detected"],
  ])("is absent from a %s row, which never published", (status, before) => {
    renderAs(ANA, { status, surface: "event", beforeClosedStatus: before });
    expect(within(row()).queryByRole("button", { name: /choose a version/ })).toBeNull();
  });

  it("is absent from the request page", () => {
    renderAs(null, { status: "geolocated", surface: "request" });
    expect(within(row()).queryByRole("button", { name: /choose a version/ })).toBeNull();
  });
});

describe("the approvals beside the actions row", () => {
  it("come with the event page of a published row, in the side, not the sticky actions", async () => {
    mocks.approvals = [stamp("a1", "maya")];
    renderAs(null, { status: "geolocated", surface: "event" });
    const approvals = await screen.findByRole("region", { name: "Approvals" });
    expect(row().contains(approvals)).toBe(false);
    expect(row().compareDocumentPosition(approvals) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each<[ActionSurface, EventStatus]>([
    ["request", "geolocated"],
    ["event", "requested"],
  ])("is absent from the %s surface of a %s row, which reads no approvals", (surface, status) => {
    renderAs(null, { status, surface });
    expect(screen.queryByRole("region", { name: "Approvals" })).toBeNull();
    expect(apiFetch).not.toHaveBeenCalledWith(
      "/events/e1/approvals?all_versions=true",
      expect.anything(),
    );
  });
});
