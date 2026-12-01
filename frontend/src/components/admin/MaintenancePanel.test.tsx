import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { MaintenancePanel } from "./MaintenancePanel";

describe("<MaintenancePanel>", () => {
  it("sends the completion digests only on the second click of its in-place confirm", async () => {
    apiFetch.mockResolvedValue({
      analysts_notified: 4,
      detections_pending: 137,
      digest_send_failures: 0,
    });
    render(<MaintenancePanel />);

    fireEvent.click(screen.getByRole("button", { name: "Send completion digests" }));
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm send completion digests" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/admin/maintenance/send-completion-digests", {
        method: "POST",
      }),
    );
    expect(await screen.findByText("Analysts emailed: 4")).toBeInTheDocument();
    expect(screen.getByText("Drafts the emails covered: 137")).toBeInTheDocument();
    expect(screen.getByText("Failed sends: 0")).toBeInTheDocument();
  });
});
