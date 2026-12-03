import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { EventActionsPanel } from "./EventActionsPanel";

const ID = "11111111-1111-1111-1111-111111111111";
const OTHER = "22222222-2222-2222-2222-222222222222";
const REQUEST = "33333333-3333-3333-3333-333333333333";
const FIELD = "Event (title, ID or link)";

describe("<EventActionsPanel>", () => {
  it("enables the actions once an event ID or link is pasted", () => {
    render(<EventActionsPanel />);
    const markGraphic = screen.getByRole("button", { name: "Mark graphic" });
    expect(markGraphic).toBeDisabled();
    expect(screen.getByRole("button", { name: "Soft delete" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(FIELD), {
      target: { value: `https://example.org/events/${ID}/v2` },
    });

    expect(screen.getByRole("button", { name: `Remove ${ID}` })).toBeInTheDocument();
    expect(markGraphic).toBeEnabled();
    expect(screen.getByRole("button", { name: "Soft delete" })).toBeEnabled();
  });

  it("tells apart two events with the same title by date and author", async () => {
    const event = { type: "event", title: "Strike on the depot", status: "geolocated", media: [] };
    apiFetch.mockResolvedValue({
      hits: [
        { ...event, id: ID, occurred_date: "2026-03-01", owner: { username: "ana" } },
        { ...event, id: OTHER, occurred_date: null, owner: { username: "bo" } },
        {
          ...event,
          id: REQUEST,
          status: "requested",
          occurred_date: null,
          created_at: "2026-04-02T10:00:00Z",
          owner: { username: "cy" },
        },
      ],
    });
    render(<EventActionsPanel />);
    const field = screen.getByLabelText(FIELD);
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: "depot" } });

    expect(await screen.findByRole("option", { name: /1 Mar 2026.*ana/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /Requested 2 Apr 2026.*cy/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /Undated.*bo/ }));
    expect(apiFetch.mock.calls[0][0]).toMatch(/^\/search\?q=depot&limit=10&type=event$/);
    expect(screen.getByRole("button", { name: "Remove Strike on the depot" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark graphic" })).toBeEnabled();
  });

  it.each([
    ["Withhold", { hidden: true }, "Withheld", "2026-10-28T09:00:00Z"],
    ["Restore", { hidden: false }, "Restored", null],
  ])("names the action on the receipt after %s", async (button, body, badge, hiddenAt) => {
    apiFetch.mockResolvedValue({ id: ID, is_graphic: false, hidden_at: hiddenAt });
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });

    fireEvent.click(screen.getByRole("button", { name: button }));
    const armed = screen.queryByRole("button", { name: `Confirm ${button.toLowerCase()}` });
    if (armed) fireEvent.click(armed);

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/events/${ID}/moderation`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    );
    expect(await screen.findByText(badge)).toBeInTheDocument();
    expect(screen.queryByText("hard")).toBeNull();
    expect(screen.queryByText("soft")).toBeNull();
  });

  it("redacts the version it names only on the second click of its in-place confirm", async () => {
    apiFetch.mockResolvedValue({ version_no: 2, redacted: true, snapshot: {}, note: null });
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });
    const redact = screen.getByRole("button", { name: "Redact" });
    expect(redact).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Redact a version"), { target: { value: "2" } });
    fireEvent.click(redact);
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm redact" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/events/${ID}/versions/2/redact`, {
        method: "POST",
      }),
    );
    expect(
      await screen.findByText("Version 2 is blank; its number stays in the history."),
    ).toBeInTheDocument();
  });

  it("offers the unused-source choice only for a hard delete", () => {
    render(<EventActionsPanel />);
    expect(screen.queryByRole("group", { name: "Unused sources" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Hard delete (GDPR)" }));
    expect(screen.getByRole("button", { name: "Delete unused sources" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    fireEvent.click(screen.getByRole("button", { name: "Soft delete (default)" }));
    expect(screen.queryByRole("group", { name: "Unused sources" })).toBeNull();
  });

  it("keeps the unused sources when asked and lists each source on the receipt", async () => {
    apiFetch.mockResolvedValue({
      event_id: ID,
      title: "Strike",
      mode: "hard",
      media_count: 1,
      sources: [
        { source_id: OTHER, title: "", outcome: "kept_in_owner_sources" },
        { source_id: REQUEST, title: "Drone clip", outcome: "cited_by_case" },
      ],
    });
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });
    fireEvent.click(screen.getByRole("button", { name: "Hard delete (GDPR)" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep them in the owner's sources" }));

    fireEvent.click(screen.getByRole("button", { name: "Hard delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm hard delete" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/events/${ID}?hard=true&keep_sources=true`, {
        method: "DELETE",
      }),
    );
    expect(
      await screen.findByText(
        "Kept sources: Untitled source (in the owner's sources), Drone clip (cited by a case).",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Deleted sources/)).toBeNull();
  });

  it("hard deletes only on the second click of its in-place confirm", async () => {
    apiFetch.mockResolvedValue({
      event_id: ID,
      title: "Strike",
      mode: "hard",
      media_count: 2,
      sources: [
        { source_id: OTHER, title: "Phone clip", outcome: "deleted" },
        { source_id: REQUEST, title: "Map", outcome: "cited_by_event" },
      ],
    });
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });
    fireEvent.click(screen.getByRole("button", { name: "Hard delete (GDPR)" }));

    fireEvent.click(screen.getByRole("button", { name: "Hard delete" }));
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Confirm hard delete" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/events/${ID}?hard=true`, {
        method: "DELETE",
      }),
    );
    expect(await screen.findByText("Swept 2 storage objects.")).toBeInTheDocument();
    expect(screen.getByText("Deleted sources: Phone clip.")).toBeInTheDocument();
    expect(screen.getByText("Kept sources: Map (cited by another event).")).toBeInTheDocument();
  });

  it("rejects negative, fractional or blank version numbers for redaction", () => {
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });
    const versionInput = screen.getByLabelText("Redact a version");
    const redact = screen.getByRole("button", { name: "Redact" });

    for (const bad of ["", "   ", "-1", "1.5"]) {
      fireEvent.change(versionInput, { target: { value: bad } });
      expect(redact).toBeDisabled();
    }

    fireEvent.change(versionInput, { target: { value: "0" } });
    expect(redact).toBeEnabled();
  });

  it("clears a prior redaction error before running a delete", async () => {
    apiFetch
      .mockRejectedValueOnce(new Error("Version not found"))
      .mockRejectedValueOnce(new Error("Cannot delete right now"));
    render(<EventActionsPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });

    fireEvent.change(screen.getByLabelText("Redact a version"), { target: { value: "9" } });
    fireEvent.click(screen.getByRole("button", { name: "Redact" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm redact" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Version not found");

    fireEvent.click(screen.getByRole("button", { name: "Soft delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm soft delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot delete right now");
  });
});
