import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { RecordTakedownPanel } from "./RecordTakedownPanel";

const ID = "44444444-4444-4444-4444-444444444444";

describe("<RecordTakedownPanel>", () => {
  it("enables actions once a case ID or link is pasted", () => {
    render(<RecordTakedownPanel />);
    expect(screen.getByRole("button", { name: "Restore" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Withhold" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Case (ID or link)"), {
      target: { value: `https://example.org/cases/${ID}` },
    });

    expect(screen.getByRole("button", { name: "Restore" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Withhold" })).toBeEnabled();
  });

  it("restores a withheld case in one click", async () => {
    apiFetch.mockResolvedValue({ case_id: ID, title: "Dossier", hidden_at: null });
    render(<RecordTakedownPanel />);
    fireEvent.change(screen.getByLabelText("Case (ID or link)"), { target: { value: ID } });

    fireEvent.click(screen.getByRole("button", { name: "Restore" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/cases/${ID}/moderation`, {
        method: "PATCH",
        body: JSON.stringify({ hidden: false }),
      }),
    );
    expect(await screen.findByText("Restored")).toBeInTheDocument();
  });

  it("supports withholding a site, source, or assist run", async () => {
    apiFetch.mockResolvedValue({
      assist_run_id: ID,
      hidden_at: "2026-11-24T09:00:00Z",
    });
    render(<RecordTakedownPanel />);
    fireEvent.click(screen.getByRole("button", { name: "Assist run" }));
    fireEvent.change(screen.getByLabelText("Assist run (ID or link)"), {
      target: { value: ID },
    });

    fireEvent.click(screen.getByRole("button", { name: "Withhold" }));
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm withhold" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(`/admin/assist-runs/${ID}/moderation`, {
        method: "PATCH",
        body: JSON.stringify({ hidden: true }),
      }),
    );
    expect(await screen.findByText("Withheld")).toBeInTheDocument();
  });
});
