import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Site } from "@/lib/sites";
import { userRow } from "@/test/auth";
import { siteRow, siteSource } from "@/test/site";

import { apiFetch } from "@/test/apiStub";
import { authState } from "@/test/authStub";

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { LinkedEvents } from "./SiteEventLists";
import { useSiteActions } from "./useSiteActions";

const SOURCE = siteSource({
  id: "s1",
  title: "Pass",
  captured_at: "2026-09-07T09:00:00Z",
  author: { id: "u2", username: "bo", avatar_url: null },
});

const SITE = siteRow({
  id: "site-1",
  zone: { type: "Polygon", coordinates: [] },
  centroid: { lat: 48, lng: 37 },
  sources: [SOURCE],
  contours: [],
  created_at: "2026-01-06T00:00:00Z",
});

function Actions({ site, onChanged }: { site: Site; onChanged: () => void }) {
  const { pinned, panels, sourcesAction, linkEventAction, sourceControls } = useSiteActions({
    site,
    onChanged,
  });
  return (
    <>
      {pinned}
      {panels}
      {sourcesAction}
      <LinkedEvents events={site.linked_events} action={linkEventAction} />
      {sourceControls(SOURCE)}
    </>
  );
}

beforeEach(() => {
  apiFetch.mockResolvedValue({});
  authState.user = userRow({ id: "u2", username: "bo" });
  authState.isAdmin = true;
});

describe("useSiteActions", () => {
  it("keeps header controls in unified order and places Add source and Link event in section actions", () => {
    render(<Actions site={SITE} onChanged={vi.fn()} />);

    const header = screen.getByRole("group", { name: "Site actions" });
    expect(
      [...header.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["v1: choose a version", "Copy link", "Withhold the site", "Report"]);
    expect(within(header).queryByRole("link", { name: "Add source" })).toBeNull();
    expect(within(header).queryByRole("button", { name: "Link event" })).toBeNull();

    expect(screen.getByRole("link", { name: "Add source" })).toHaveAttribute(
      "href",
      "/sites/site-1/sources/new",
    );
    expect(screen.getByText("No linked events yet.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Link event" }));
    expect(screen.getByRole("heading", { name: "Link one of my events" })).toBeInTheDocument();
  });

  it("hides section actions and empty Linked events for signed-out readers", () => {
    authState.user = null;
    authState.isAdmin = false;
    render(<Actions site={SITE} onChanged={vi.fn()} />);

    expect(screen.queryByRole("link", { name: "Add source" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Link event" })).toBeNull();
    expect(screen.queryByText("No linked events yet.")).toBeNull();
  });

  it("withholds the site on the second click of its in-place confirm, with no dialog", async () => {
    const onChanged = vi.fn();
    render(<Actions site={SITE} onChanged={onChanged} />);

    fireEvent.click(screen.getByRole("button", { name: "Withhold the site" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm withhold the site" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/sites/site-1/moderation", {
        method: "PATCH",
        body: JSON.stringify({ hidden: true }),
      }),
    );
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("restores a withheld site at once", async () => {
    render(<Actions site={{ ...SITE, hidden_at: "2026-10-01T00:00:00Z" }} onChanged={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Restore the site" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/sites/site-1/moderation", {
        method: "PATCH",
        body: JSON.stringify({ hidden: false }),
      }),
    );
  });

  it("removes its filer's source on the second click, and shows a refusal in the panels", async () => {
    authState.isAdmin = false;
    apiFetch.mockRejectedValue(new Error("The source carries a contour"));
    render(<Actions site={SITE} onChanged={vi.fn()} />);

    const remove = screen.getByRole("button", { name: /^Remove / });
    fireEvent.click(remove);
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Confirm remove / }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/sites/site-1/sources/s1", { method: "DELETE" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("carries a contour");
  });
});
