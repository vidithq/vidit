import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Notification } from "@/lib/notifications";
import { eventDetail, filedVersion } from "@/test/eventDetail";

import { apiFetch, apiFetchPage } from "@/test/apiStub";

const mocks = vi.hoisted(() => ({
  refresh: vi.fn(),
}));

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));
vi.mock("@/contexts/NotificationsContext", () => ({
  useUnreadNotifications: () => ({ unread: 0, refresh: mocks.refresh }),
}));

import NotificationsPage from "./page";

const approvedEvent: Notification = {
  id: "n2",
  kind: "approval_received",
  created_at: "2026-10-12T09:00:00Z",
  actor: { id: "u2", username: "bo", avatar_url: null },
  event: { id: "e1", title: "Strike on the depot" },
  organization: null,
  read_at: null,
};
const follower: Notification = {
  id: "n1",
  kind: "new_follower",
  created_at: "2026-10-10T09:00:00Z",
  actor: { id: "u3", username: "cy", avatar_url: null },
  event: null,
  organization: null,
  read_at: "2026-10-11T09:00:00Z",
};
const orgInvite: Notification = {
  id: "n3",
  kind: "organization_invite",
  created_at: "2026-10-13T09:00:00Z",
  actor: { id: "u2", username: "bo", avatar_url: null },
  event: null,
  organization: { slug: "osw", name: "Open Source Watch", avatar_url: null },
  read_at: null,
};

function serve(items: Notification[]) {
  apiFetchPage.mockResolvedValue({ items, nextCursor: null });
}

describe("NotificationsPage", () => {
  beforeEach(() => {
    apiFetch.mockResolvedValue(undefined);
  });

  it("lists rows under New and Earlier, each linking to what it names", async () => {
    serve([approvedEvent, follower]);
    render(<NotificationsPage />);

    const approvedRow = await screen.findByRole("link", {
      name: /bo approved your geolocation: Strike on the depot/,
    });
    expect(approvedRow).toHaveAttribute("href", "/events/e1");
    expect(screen.getByRole("link", { name: /cy followed you/ })).toHaveAttribute(
      "href",
      "/profile/cy",
    );

    const fresh = screen.getByRole("heading", { name: "New" }).parentElement!;
    expect(fresh).toContainElement(approvedRow);
    expect(screen.getByRole("heading", { name: "Earlier" })).toBeInTheDocument();
  });

  it("links an organization invite to the organization page", async () => {
    serve([orgInvite]);
    render(<NotificationsPage />);

    expect(
      await screen.findByRole("link", { name: /bo invited you to join Open Source Watch/ }),
    ).toHaveAttribute("href", "/organizations/osw");
  });

  it("marks the unread rows it shows read, then refreshes the dot", async () => {
    serve([approvedEvent, follower]);
    render(<NotificationsPage />);

    await waitFor(() => expect(mocks.refresh).toHaveBeenCalled());
    expect(apiFetch).toHaveBeenCalledWith("/notifications/read", {
      method: "POST",
      body: JSON.stringify({ ids: ["n2"] }),
    });
  });

  it("marks a long unread feed in requests of at most 100 ids, each id once", async () => {
    const unread = Array.from({ length: 150 }, (_, i) => ({ ...approvedEvent, id: `u${i}` }));
    apiFetchPage
      .mockResolvedValueOnce({ items: unread.slice(0, 100), nextCursor: "c1" })
      .mockResolvedValueOnce({ items: unread.slice(100), nextCursor: null });
    render(<NotificationsPage />);

    await waitFor(() => expect(mocks.refresh).toHaveBeenCalled());
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    await waitFor(() => expect(mocks.refresh).toHaveBeenCalledTimes(2));

    const posted = apiFetch.mock.calls
      .filter(([path]) => path === "/notifications/read")
      .map(([, init]) => JSON.parse(init.body).ids as string[]);
    expect(posted.map((ids) => ids.length)).toEqual([100, 50]);
    expect(new Set(posted.flat()).size).toBe(150);
  });

  it("marks nothing when every row is already read", async () => {
    serve([follower]);
    render(<NotificationsPage />);

    await screen.findByRole("link", { name: /cy followed you/ });
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("offers no action: an invitation or a request row only links to where you answer it", async () => {
    const invite: Notification = {
      ...follower,
      id: "n3",
      kind: "co_geolocator_invite",
      event: { id: "e9", title: "Bridge strike" },
    };
    const asked: Notification = {
      ...follower,
      id: "n7",
      kind: "approval_request_received",
      event: { id: "e8", title: "Bridge strike" },
    };
    serve([invite, asked, orgInvite]);
    render(<NotificationsPage />);

    expect(
      await screen.findByRole("link", { name: /cy invited you to share the credit of: Bridge strike/ }),
    ).toHaveAttribute("href", "/events/e9");
    expect(screen.getByRole("link", { name: /cy asked you to approve: Bridge strike/ })).toHaveAttribute(
      "href",
      "/events/e8",
    );
    expect(screen.getByRole("link", { name: /bo invited you to join Open Source Watch/ })).toHaveAttribute(
      "href",
      "/organizations/osw",
    );
    expect(screen.queryByRole("button", { name: /Accept|Decline|Approve/ })).toBeNull();
  });

  it("keeps the arrow and the dismiss cross inside the block", async () => {
    serve([follower]);
    render(<NotificationsPage />);

    const link = await screen.findByRole("link", { name: /cy followed you/ });
    const block = link.parentElement!;
    const remove = screen.getByRole("button", { name: "Dismiss notification" });
    const arrow = block.querySelector("svg.lucide-arrow-right")!;
    expect(block).toContainElement(remove);
    expect(link.contains(remove)).toBe(false);
    expect(remove.compareDocumentPosition(arrow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("dismisses a row at once from its cross, then reloads the feed and the dot", async () => {
    serve([follower]);
    render(<NotificationsPage />);

    await screen.findByRole("link", { name: /cy followed you/ });
    const loads = apiFetchPage.mock.calls.length;
    const dismiss = screen.getByRole("button", { name: "Dismiss notification" });
    expect(dismiss.querySelector("svg.lucide-x")).not.toBeNull();
    fireEvent.click(dismiss);

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/notifications/n1", { method: "DELETE" }),
    );
    await waitFor(() => expect(apiFetchPage.mock.calls.length).toBeGreaterThan(loads));
    expect(mocks.refresh).toHaveBeenCalled();
  });

  it("keeps the row and says so when the dismiss fails", async () => {
    serve([follower]);
    apiFetch.mockRejectedValue(new Error("boom"));
    render(<NotificationsPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Dismiss notification" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /cy followed you/ })).toBeInTheDocument();
  });

  it("offers no approval: re-approval and review rows link to the event page", async () => {
    const organization = { slug: "osw", name: "Open Source Watch", avatar_url: null };
    const reapprove: Notification = {
      ...follower,
      id: "n5",
      kind: "re_approve_requested",
      event: { id: "e7", title: "Depot fire" },
    };
    const asked: Notification = {
      ...follower,
      id: "n6",
      kind: "approval_request_received",
      event: { id: "e8", title: "Bridge strike" },
      organization,
    };
    serve([reapprove, asked]);
    render(<NotificationsPage />);

    expect(
      await screen.findByRole("link", {
        name: /cy published a new version of a geolocation you approved: Depot fire/,
      }),
    ).toHaveAttribute("href", "/events/e7");
    expect(
      screen.getByRole("link", { name: /cy asked Open Source Watch to approve: Bridge strike/ }),
    ).toHaveAttribute("href", "/events/e8");
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("leads a new source version to the source page", async () => {
    const versioned: Notification = {
      ...follower,
      id: "n11",
      kind: "source_version_published",
      source: { id: "s3", title: "Drone clip", version_no: 4 },
    };
    serve([versioned, { ...versioned, id: "n12", source: { id: "s4", title: "", version_no: 2 } }]);
    render(<NotificationsPage />);

    const named = await screen.findByRole("link", {
      name: /cy published version 4 of a source you cite: Drone clip/,
    });
    expect(named).toHaveAttribute("href", "/sources/s3");
    expect(named).toHaveTextContent(/New source version · /);
    expect(
      screen.getByRole("link", { name: /cy published version 2 of a source you cite$/ }),
    ).toHaveAttribute("href", "/sources/s4");
  });

  it("labels an answered approval request with how it ended", async () => {
    const asked: Notification = {
      ...follower,
      id: "n9",
      kind: "approval_request_received",
      event: { id: "e8", title: "Bridge strike" },
      approval_request_status: "approved",
    };
    serve([asked, { ...asked, id: "n10", approval_request_status: "declined" }]);
    render(<NotificationsPage />);

    const links = await screen.findAllByRole("link", {
      name: /cy asked you to approve: Bridge strike/,
    });
    expect(links[0]).toHaveTextContent(/Approval request · .* · Approved/);
    expect(links[1]).toHaveTextContent(/Approval request · .* · Declined/);
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
  });

  it("leads each row with who is behind it: a picture, a logo, or the kind's icon", async () => {
    const approved: Notification = {
      ...approvedEvent,
      id: "n21",
      kind: "approval_received",
      actor: { id: "u2", username: "bo", avatar_url: "https://cdn.test/bo.png" },
      organization: { slug: "osw", name: "Open Source Watch", avatar_url: "https://cdn.test/osw.png" },
    };
    const system: Notification = {
      ...approvedEvent,
      id: "n22",
      kind: "organization_approval_removed",
      actor: null,
      organization: null,
      organization_name: "Sahel Desk",
    };
    serve([
      { ...follower, actor: { id: "u3", username: "cy", avatar_url: "https://cdn.test/cy.png" } },
      approved,
      system,
    ]);
    render(<NotificationsPage />);

    const analyst = await screen.findByRole("link", { name: /cy followed you/ });
    expect(analyst.querySelector("img")).toHaveAttribute("src", "https://cdn.test/cy.png");

    const organization = screen.getByRole("link", { name: /bo approved your geolocation for Open Source Watch/ });
    expect(organization.querySelector("img")).toHaveAttribute("src", "https://cdn.test/osw.png");

    const fallback = screen.getByRole("link", { name: /Sahel Desk was removed from Vidit/ });
    expect(fallback.querySelector("img")).toBeNull();
    expect(fallback.querySelector("svg.lucide-building-2")).not.toBeNull();
  });

  it("explains the empty feed", async () => {
    serve([]);
    render(<NotificationsPage />);

    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument();
  });
});
