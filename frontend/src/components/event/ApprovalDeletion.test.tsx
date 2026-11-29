import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApiResource } from "@/hooks/useApiResource";
import { allApprovalsPath, type Approval, type ApprovalList } from "@/lib/approvals";
import { eventDetail } from "@/test/eventDetail";

import { apiFetch } from "@/test/apiStub";
import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { ApiError } from "@/lib/api";
import { VersionApprovals } from "./Approvals";
import { useEventApprovals } from "./EventApprovals";

const ALL = "/events/e1/approvals?all_versions=true";
const event = { ...eventDetail("e1", "Bridge strike"), version_no: 2, geolocators: [] };
const approval: Approval = {
  id: "a1",
  version_no: 2,
  reviewer: { id: "u2", username: "bo" },
  created_at: "2026-10-15T09:00:00Z",
  current: true,
  organization: null,
};

function Panel() {
  const approvals = useApiResource<ApprovalList>(allApprovalsPath(event.id));
  return <>{useEventApprovals(event, approvals).summary}</>;
}

let rows: Approval[];

beforeEach(() => {
  authState.user = userRow({ id: "u9", username: "root" });
  authState.isAdmin = false;
  rows = [approval];
  apiFetch.mockImplementation((path: string, init?: { method?: string }) => {
    if (init?.method === "DELETE") {
      rows = [];
      return Promise.resolve(undefined);
    }
    return Promise.resolve(
      path === ALL
        ? {
            items: rows,
            viewer_can_approve: false,
            eligible_organizations: [],
            viewer_can_request_approval: false,
          }
        : [],
    );
  });
});

const deleteCalls = () => apiFetch.mock.calls.filter(([, init]) => init?.method === "DELETE");
const trash = () => screen.findByRole("button", { name: "Delete approval by bo" });

describe("deleting an approval", () => {
  it("is hidden from a reader who is not a site admin", async () => {
    render(<Panel />);
    await screen.findByRole("list", { name: "Approved by" });
    expect(screen.queryByRole("button", { name: /Delete approval/ })).toBeNull();
  });

  it("puts a delete control on each stamp for a site admin", async () => {
    authState.isAdmin = true;
    render(<Panel />);
    const control = await trash();
    const stamp = within(screen.getByRole("list", { name: "Approved by" })).getByRole("listitem");
    expect(stamp).toContainElement(control);
  });

  it("deletes from a filed version's stamps", async () => {
    authState.isAdmin = true;
    const V1 = "/events/e1/approvals?version_no=1";
    rows = [{ ...approval, version_no: 1, current: false }];
    apiFetch.mockImplementation((path: string, init?: { method?: string }) => {
      if (init?.method === "DELETE") {
        rows = [];
        return Promise.resolve(undefined);
      }
      return Promise.resolve(
        path === V1
          ? {
              items: rows,
              viewer_can_approve: false,
              eligible_organizations: [],
              viewer_can_request_approval: false,
            }
          : [],
      );
    });
    const { container } = render(<VersionApprovals event={event} versionNo={1} />);
    fireEvent.click(await trash());
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete approval by bo" }));
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(deleteCalls()).toEqual([["/admin/approvals/a1", { method: "DELETE" }]]);
  });

  it("arms in place on the first click, with no dialog, and deletes on the second", async () => {
    authState.isAdmin = true;
    render(<Panel />);
    fireEvent.click(await trash());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(deleteCalls()).toHaveLength(0);
    const armed = screen.getByRole("button", { name: "Confirm delete approval by bo" });
    expect(armed.querySelector("svg.lucide-trash-2, svg.lucide-trash2")).not.toBeNull();
    fireEvent.click(armed);
    await waitFor(() => expect(deleteCalls()).toEqual([["/admin/approvals/a1", { method: "DELETE" }]]));
    await waitFor(() =>
      expect(screen.queryByRole("list", { name: "Approved by" })).toBeNull(),
    );
  });

  it("sends nothing when Escape disarms it", async () => {
    authState.isAdmin = true;
    render(<Panel />);
    fireEvent.click(await trash());
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(await trash());
    expect(deleteCalls()).toHaveLength(0);
  });

  it("explains an approval that no longer exists under the stamps", async () => {
    authState.isAdmin = true;
    apiFetch.mockImplementation((path: string, init?: { method?: string }) =>
      init?.method === "DELETE"
        ? Promise.reject(new ApiError("not found", 404, "approval_not_found"))
        : Promise.resolve(
            path === ALL
              ? {
                  items: rows,
                  viewer_can_approve: false,
                  eligible_organizations: [],
                  viewer_can_request_approval: false,
                }
              : [],
          ),
    );
    render(<Panel />);
    fireEvent.click(await trash());
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete approval by bo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("no longer exists");
    expect(screen.getByRole("list", { name: "Approved by" })).toBeInTheDocument();
  });
});
