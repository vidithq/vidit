import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { CaseModerationPanel } from "./CaseModerationPanel";

const ID = "44444444-4444-4444-4444-444444444444";
const FIELD = "Case (ID or link)";

describe("<CaseModerationPanel>", () => {
  it("enables its two actions once a case ID or link is pasted", () => {
    render(<CaseModerationPanel />);
    expect(screen.getByRole("button", { name: "Restore" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Withhold" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(FIELD), {
      target: { value: `https://example.org/cases/${ID}` },
    });

    expect(screen.getByRole("button", { name: "Restore" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Withhold" })).toBeEnabled();
  });

  it("restores a withheld case in one click", async () => {
    apiFetch.mockResolvedValue({ case_id: ID, title: "Dossier", hidden_at: null });
    render(<CaseModerationPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });

    fireEvent.click(screen.getByRole("button", { name: "Restore" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/cases/${ID}/moderation`, {
        method: "PATCH",
        body: JSON.stringify({ hidden: false }),
      }),
    );
    expect(await screen.findByText("Restored")).toBeInTheDocument();
    expect(screen.getByText("Visible on every public read.")).toBeInTheDocument();
  });

  it("hides only on the second click of its in-place confirm", async () => {
    apiFetch.mockResolvedValue({
      case_id: ID,
      title: "Dossier",
      hidden_at: "2026-11-24T09:00:00Z",
    });
    render(<CaseModerationPanel />);
    fireEvent.change(screen.getByLabelText(FIELD), { target: { value: ID } });

    fireEvent.click(screen.getByRole("button", { name: "Withhold" }));
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm withhold" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/cases/${ID}/moderation`, {
        method: "PATCH",
        body: JSON.stringify({ hidden: true }),
      }),
    );
    expect(await screen.findByText("Withheld")).toBeInTheDocument();
  });
});
