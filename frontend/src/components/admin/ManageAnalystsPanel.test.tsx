import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { ManageAnalystsPanel } from "./ManageAnalystsPanel";

const ana = {
  id: "u1",
  username: "ana",
  email: "ana@example.org",
  is_admin: false,
  x_handle: null,
  is_invite_minting_enabled: false,
  assist_quota: {
    geolocate_used: 2,
    geolocate_limit: 2,
    prove_used: 1,
    prove_limit: 10,
  },
  sponsor: null,
  created_at: "2026-10-01T00:00:00Z",
};

describe("<ManageAnalystsPanel>", () => {
  it("picks an analyst from the search and hard deletes from the dialog", async () => {
    apiFetch.mockImplementation((path: string) =>
      Promise.resolve(
        path.startsWith("/admin/users?q=")
          ? [ana]
          : { username: "ana", mode: "hard", cascaded_events: 1, transferred_events: 0, media_count: 2 },
      ),
    );
    render(<ManageAnalystsPanel />);

    const field = screen.getByLabelText("Find an analyst (username or email)");
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: "ana@" } });
    fireEvent.click(await screen.findByRole("option", { name: /^ana/ }));
    expect(screen.getByText("ana@example.org")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Actions for ana" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Hard delete" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Hard delete is irreversible.");
    expect(apiFetch).toHaveBeenCalledTimes(1);
    fireEvent.click(within(dialog).getByRole("button", { name: "Hard delete" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/users/u1?hard=true", { method: "DELETE" }),
    );
    expect(
      await screen.findByText("Erased the account, 1 event and 2 storage objects."),
    ).toBeInTheDocument();
    expect(screen.queryByText("ana@example.org")).toBeNull();
  });

  it("shows daily Assist usage and resets limits from the confirm dialog", async () => {
    apiFetch.mockImplementation((path: string) =>
      Promise.resolve(
        path.startsWith("/admin/users?q=")
          ? [ana]
          : {
              user_id: "u1",
              username: "ana",
              geolocate_cleared: 2,
              prove_cleared: 1,
              reset_at: "2026-10-21T12:00:00Z",
            },
      ),
    );
    render(<ManageAnalystsPanel />);

    const field = screen.getByLabelText("Find an analyst (username or email)");
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: "ana" } });
    fireEvent.click(await screen.findByRole("option", { name: /^ana/ }));

    expect(screen.getByText("Assist daily limits")).toBeInTheDocument();
    expect(screen.getByText("Limit reached")).toBeInTheDocument();
    expect(screen.getByText("Geolocate 2/2 · Prove 1/10 today (UTC)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Reset Assist limits for ana?");
    fireEvent.click(within(dialog).getByRole("button", { name: "Reset limits" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/users/u1/assist-quota/reset", {
        method: "POST",
      }),
    );
    expect(
      await screen.findByText(
        "Cleared 2 geolocate runs and 1 prove run from today's Assist quota.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Geolocate 0/2 · Prove 0/10 today (UTC)")).toBeInTheDocument();
    expect(screen.queryByText("Limit reached")).toBeNull();
  });

  it("hides Assist daily limits for admin accounts", async () => {
    apiFetch.mockResolvedValue([{ ...ana, is_admin: true }]);
    render(<ManageAnalystsPanel />);

    const field = screen.getByLabelText("Find an analyst (username or email)");
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: "ana" } });
    fireEvent.click(await screen.findByRole("option", { name: /^ana/ }));

    expect(screen.queryByText("Assist daily limits")).toBeNull();
  });
});
