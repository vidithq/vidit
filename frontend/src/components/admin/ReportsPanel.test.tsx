import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch, apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { ReportsPanel } from "./ReportsPanel";

const report = (id: string) => ({
  id,
  event_id: `event-${id}`,
  event: {
    id: `event-${id}`,
    title: `Strike ${id}`,
    owner: { id: "u2", username: "reported_author", avatar_url: null },
  },
  case: null,
  reason: "other",
  details: `Report ${id}`,
  reporter_id: null,
  reporter_name: null,
  reporter_email: null,
  good_faith_confirmed: false,
  created_at: "2026-10-01T00:00:00Z",
  resolved_at: null,
  resolution: null,
  resolution_note: null,
});

const page = (ids: string[], pageNo: number, total: number) => ({
  items: { items: ids.map(report), total, page: pageNo, per_page: 20 },
  nextCursor: null,
});

describe("<ReportsPanel>", () => {
  it("walks the offset pages with Show more", async () => {
    apiFetchPage
      .mockResolvedValueOnce(page(["r1"], 1, 21))
      .mockResolvedValueOnce(page(["r2"], 2, 21));
    render(<ReportsPanel />);

    expect(await screen.findByText("Report r1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));

    expect(await screen.findByText("Report r2")).toBeInTheDocument();
    expect(screen.getByText("Report r1")).toBeInTheDocument();
    expect(apiFetchPage.mock.calls.map((call) => call[0])).toEqual([
      "/admin/reports?page=1&per_page=20",
      "/admin/reports?page=2&per_page=20",
    ]);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("names a reported event by its title and author", async () => {
    apiFetchPage.mockResolvedValue(page(["r1"], 1, 1));
    render(<ReportsPanel />);

    expect(await screen.findByRole("link", { name: "Strike r1" })).toHaveAttribute(
      "href",
      "/events/event-r1",
    );
    expect(screen.getByText("reported_author")).toBeInTheDocument();
    expect(screen.queryByText("Open the event")).toBeNull();
  });

  it("withholds the event only on the second click of its in-place confirm", async () => {
    apiFetchPage.mockResolvedValue(page(["r1"], 1, 1));
    apiFetch.mockResolvedValue({});
    render(<ReportsPanel />);

    fireEvent.click(await screen.findByRole("button", { name: "Withhold the event" }));
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Confirm withhold the event" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/reports/r1/resolve", {
        method: "POST",
        body: JSON.stringify({ resolution: "hidden" }),
      }),
    );
  });

  it("keeps a case its owner deleted judgeable", async () => {
    const deleted = {
      ...report("r1"),
      event_id: null,
      event: null,
      case: {
        id: "c1",
        title: "Deleted shelf",
        owner: { id: "u1", username: "owner", avatar_url: null },
        deleted_at: "2026-10-02T00:00:00Z",
      },
    };
    apiFetchPage.mockResolvedValue({
      items: { items: [deleted], total: 1, page: 1, per_page: 20 },
      nextCursor: null,
    });
    render(<ReportsPanel />);

    expect(await screen.findByText("Deleted by its owner")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Deleted shelf" })).toBeInTheDocument();
    expect(screen.queryByText("Reported item deleted")).toBeNull();
    expect(screen.getByRole("button", { name: "Withhold the case" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
  });

  it("names a reported site and offers to hide it, not to mark it graphic", async () => {
    const site = {
      ...report("r1"),
      event_id: null,
      event: null,
      site: { id: "s1", name: "Kerrin Flats depot", owner: { id: "u1", username: "owner", avatar_url: null } },
    };
    apiFetchPage.mockResolvedValue({
      items: { items: [site], total: 1, page: 1, per_page: 20 },
      nextCursor: null,
    });
    render(<ReportsPanel />);

    expect(await screen.findByRole("link", { name: "Kerrin Flats depot" })).toHaveAttribute("href", "/sites/s1");
    expect(screen.getByRole("button", { name: "Withhold the site" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark graphic" })).toBeNull();
    expect(screen.queryByText("Reported item deleted")).toBeNull();
  });

  it("names a reported source and offers both Mark graphic and Withhold the source", async () => {
    const reportedSource = {
      ...report("r1"),
      event_id: null,
      event: null,
      source: {
        id: "src-1",
        title: "Drone clip",
        owner: { id: "u1", username: "owner", avatar_url: null },
      },
    };
    apiFetchPage.mockResolvedValue({
      items: { items: [reportedSource], total: 1, page: 1, per_page: 20 },
      nextCursor: null,
    });
    render(<ReportsPanel />);

    expect(await screen.findByRole("link", { name: "Drone clip" })).toHaveAttribute(
      "href",
      "/sources/src-1",
    );
    expect(screen.getByRole("button", { name: "Mark graphic" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Withhold the source" })).toBeInTheDocument();
    expect(screen.queryByText("Reported item deleted")).toBeNull();
  });

  it("names a reported assist run and offers to withhold it, not to mark it graphic", async () => {
    const reportedRun = {
      ...report("r1"),
      event_id: null,
      event: null,
      assist_run: {
        id: "run-1",
        title: null,
        mode: "geolocate",
        source_url: "https://example.com/post/1",
        author: { id: "u1", username: "owner", avatar_url: null },
      },
    };
    apiFetchPage.mockResolvedValue({
      items: { items: [reportedRun], total: 1, page: 1, per_page: 20 },
      nextCursor: null,
    });
    render(<ReportsPanel />);

    expect(await screen.findByRole("link", { name: "example.com" })).toHaveAttribute(
      "href",
      "/assist/run-1",
    );
    expect(screen.getByRole("button", { name: "Withhold the assist run" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark graphic" })).toBeNull();
    expect(screen.queryByText("Reported item deleted")).toBeNull();
  });

  it("displays reporter contact details and forwards an optional resolution note", async () => {
    const withContact = {
      ...report("r1"),
      reporter_name: "Claire Martin",
      reporter_email: "claire@example.org",
      good_faith_confirmed: true,
    };
    apiFetchPage.mockResolvedValue({
      items: { items: [withContact], total: 1, page: 1, per_page: 20 },
      nextCursor: null,
    });
    apiFetch.mockResolvedValue({});
    render(<ReportsPanel />);

    expect(await screen.findByText("Claire Martin")).toBeInTheDocument();
    expect(screen.getByText("claire@example.org")).toBeInTheDocument();
    expect(screen.getByText("Good faith")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Resolution note"), {
      target: { value: "  Public documentary record.  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/reports/r1/resolve", {
        method: "POST",
        body: JSON.stringify({
          resolution: "dismissed",
          resolution_note: "Public documentary record.",
        }),
      }),
    );
  });
});
