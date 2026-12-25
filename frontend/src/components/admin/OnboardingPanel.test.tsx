import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch, apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { OnboardingPanel } from "./OnboardingPanel";

const code = {
  id: "c1",
  code: "abcdef123456",
  status: "active",
  sponsor: null,
  redeemer: null,
  used_at: null,
  expires_at: null,
  created_at: "2026-10-01T00:00:00Z",
  x_handle: null,
  can_revoke: true,
  can_delete: true,
};

beforeEach(() => {
  apiFetchPage.mockResolvedValue({ items: [code], nextCursor: null });
});

const deletedCode = {
  ...code,
  status: "used",
  can_revoke: false,
  can_delete: false,
  used_at: "2026-10-02T00:00:00Z",
  redeemer: {
    user_id: "u1",
    username: "ana",
    email: "ana@example.org",
    is_admin: false,
    x_handle: null,
    is_invite_minting_enabled: true,
    archives_imported: 0,
    bot_detection_count: 0,
    draft_count: 0,
    geolocated_count: 3,
    assist_run_count: 0,
    last_seen_at: null,
    deleted_at: "2026-10-20T10:00:00Z",
  },
};

async function manageDeletedAccount() {
  apiFetchPage.mockResolvedValue({ items: [deletedCode], nextCursor: null });
  render(<OnboardingPanel />);
  fireEvent.click(await screen.findByRole("button", { name: "Manage" }));
  fireEvent.click(screen.getByRole("button", { name: "Actions for ana" }));
}

async function openItem(name: string) {
  fireEvent.click(await screen.findByRole("button", { name: "More actions for abcdef" }));
  fireEvent.click(screen.getByRole("menuitem", { name }));
  return screen.getByRole("dialog");
}

describe("<OnboardingPanel>", () => {
  it("revokes a code only from the confirm dialog", async () => {
    apiFetch.mockResolvedValue({ ...code, status: "revoked" });
    render(<OnboardingPanel />);

    const dialog = await openItem("Revoke");
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/invite-codes/c1/revoke", {
        method: "POST",
      }),
    );
    await waitFor(() => expect(apiFetchPage).toHaveBeenCalledTimes(2));
  });

  it("marks a soft-deleted account and offers only Restore and Hard delete", async () => {
    await manageDeletedAccount();

    expect(screen.getByText("Soft-deleted")).toBeInTheDocument();
    expect(screen.getByText("Soft-deleted 20 Oct 2026, 10:00 UTC")).toBeInTheDocument();
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Restore",
      "Hard delete",
    ]);
    expect(screen.queryByText("Can mint invite codes")).toBeNull();
    expect(screen.queryByText("Assist daily limits")).toBeNull();
  });

  it("restores a soft-deleted account from the confirm dialog", async () => {
    apiFetch.mockResolvedValue({ user_id: "u1", username: "ana", restored_events: 3 });
    await manageDeletedAccount();

    fireEvent.click(screen.getByRole("menuitem", { name: "Restore" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Restore" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/users/u1/restore", { method: "POST" }),
    );
    expect(
      await screen.findByText(
        "Restored the account and 3 events. Link its X handle again if it had one.",
      ),
    ).toBeInTheDocument();
  });

  it("sums up what a hard delete erased", async () => {
    apiFetch.mockResolvedValue({
      user_id: "u1",
      username: "ana",
      mode: "hard",
      deleted_at: null,
      cascaded_events: 3,
      transferred_events: 1,
      media_count: 7,
    });
    await manageDeletedAccount();

    fireEvent.click(screen.getByRole("menuitem", { name: "Hard delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Hard delete" }));

    expect(
      await screen.findByText(
        "Erased the account, 3 events and 7 storage objects. Handed 1 event to a co-geolocator.",
      ),
    ).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/admin/users/u1?hard=true", { method: "DELETE" });
  });

  it("keeps the dialog open with the refusal when a delete fails", async () => {
    apiFetch.mockRejectedValue(new Error());
    render(<OnboardingPanel />);

    const dialog = await openItem("Delete");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Failed to delete invite code",
    );
    expect(apiFetch).toHaveBeenCalledWith("/admin/invite-codes/c1", { method: "DELETE" });
  });

  it("formats used_at and last_seen_at in UTC rather than local timezone", async () => {
    apiFetchPage.mockResolvedValue({
      items: [
        {
          ...deletedCode,
          used_at: "2026-10-02T01:30:00Z",
          redeemer: {
            ...deletedCode.redeemer,
            deleted_at: null,
            last_seen_at: "2026-10-21T02:15:00Z",
          },
        },
      ],
      nextCursor: null,
    });
    render(<OnboardingPanel />);

    expect(await screen.findByText("21 Oct 2026")).toHaveAttribute(
      "title",
      "21 Oct 2026, 02:15 UTC",
    );
    expect(screen.getByText("ana")).toHaveAttribute("title", "2 Oct 2026, 01:30 UTC");
  });

  it("shows the Assist runs column header and per-analyst counts", async () => {
    apiFetchPage.mockResolvedValue({
      items: [
        code,
        {
          ...deletedCode,
          id: "c2",
          code: "fedcba654321",
          redeemer: {
            ...deletedCode.redeemer,
            deleted_at: null,
            assist_run_count: 4,
          },
        },
      ],
      nextCursor: null,
    });
    render(<OnboardingPanel />);

    expect(await screen.findByTitle("Assist runs")).toBeInTheDocument();
    const rows = screen.getAllByRole("row");
    const unredeemedCells = within(rows[1]).getAllByRole("cell");
    const redeemedCells = within(rows[2]).getAllByRole("cell");
    expect(unredeemedCells[9]).toHaveTextContent("—");
    expect(redeemedCells[9]).toHaveTextContent("4");
  });
});
