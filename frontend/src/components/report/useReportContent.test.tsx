import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useReportContent } from "./useReportContent";
import { apiFetch } from "@/test/apiStub";
import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { pickOption } from "@/test/options";
import type { ReportTargetKind } from "@/lib/reports";

vi.mock("@/lib/api", () => import("@/test/apiStub"));

vi.mock("next/navigation", () => import("@/test/navigationStub"));

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

beforeEach(() => {
  authState.user = userRow({ username: "me" });
});

function ReportHarness({
  eventId,
  kind = "event",
}: {
  eventId: string;
  kind?: ReportTargetKind;
}) {
  const { trigger, panel } = useReportContent(kind, eventId);
  return (
    <>
      {trigger}
      {panel}
    </>
  );
}

describe("useReportContent state per target", () => {
  it("opens the report as a dialog with no preselected reason and Cancel first", () => {
    render(<ReportHarness eventId="e1" />);
    const trigger = screen.getByRole("button", { name: "Report" });
    expect(trigger).toHaveAttribute("aria-haspopup", "dialog");

    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Report this event" });
    expect(dialog).toContainElement(screen.getByLabelText("Reason"));
    expect(screen.getByLabelText("Reason")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Send report" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Which reason fits?" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("resets an open, half-filled form when the event changes", () => {
    const { rerender } = render(<ReportHarness eventId="e1" />);
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    pickOption("Reason", "Copyright");
    fireEvent.change(screen.getByLabelText("Details"), {
      target: { value: "half a sentence" },
    });

    rerender(<ReportHarness eventId="e2" />);

    // Closed, and nothing of the previous event's draft survives.
    expect(screen.queryByLabelText("Details")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    expect(screen.getByLabelText("Reason")).toHaveValue("");
    expect(screen.queryByLabelText("Details")).toBeNull();
  });

  it("sends a fast graphic_not_flagged report without contact fields and resets on next row", async () => {
    apiFetch.mockResolvedValue(undefined);
    const { rerender } = render(<ReportHarness eventId="e1" />);
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    pickOption("Reason", "Graphic content, not flagged");
    expect(screen.queryByLabelText("Full name or organization")).toBeNull();
    expect(screen.getByRole("button", { name: "Send report" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent(
        "Report received. An admin reviews it and decides what happens to the event."
      )
    );
    expect(apiFetch).toHaveBeenCalledWith("/reports", {
      method: "POST",
      body: JSON.stringify({
        kind: "event",
        target_id: "e1",
        reason: "graphic_not_flagged",
        details: null,
      }),
    });
    expect(screen.queryByRole("button", { name: "Report" })).toBeNull();

    rerender(<ReportHarness eventId="e2" />);

    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("button", { name: "Report" })).toBeInTheDocument();
  });

  it("allows anonymous CSAM reporting under illegal_content without name or email", async () => {
    authState.user = null;
    apiFetch.mockResolvedValue(undefined);
    render(<ReportHarness eventId="e1" />);
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    pickOption("Reason", "Illegal content");

    fireEvent.change(screen.getByLabelText("Details"), {
      target: { value: "Suspected CSAM content requiring removal." },
    });
    fireEvent.click(screen.getByLabelText(/Report anonymously/i));
    expect(screen.queryByLabelText("Full name or organization")).toBeNull();
    expect(screen.queryByLabelText("Email address")).toBeNull();

    expect(screen.getByRole("button", { name: "Send report" })).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/I confirm in good faith/i));
    expect(screen.getByRole("button", { name: "Send report" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/reports", {
        method: "POST",
        body: JSON.stringify({
          kind: "event",
          target_id: "e1",
          reason: "illegal_content",
          details: "Suspected CSAM content requiring removal.",
          good_faith_confirmed: true,
          anonymous_csam: true,
          reporter_name: null,
          reporter_email: null,
        }),
      })
    );
  });
});

describe("useReportContent per kind", () => {
  it.each(["event", "case", "site"] as const)(
    "sends a DSA takedown report for a %s with name, email, and good faith",
    async (kind) => {
      authState.user = null;
      apiFetch.mockResolvedValue(undefined);
      render(<ReportHarness kind={kind} eventId="x1" />);

      fireEvent.click(screen.getByRole("button", { name: "Report" }));
      expect(screen.getByText(`Report this ${kind}`)).toBeInTheDocument();
      pickOption("Reason", "Illegal content");

      const submit = screen.getByRole("button", { name: "Send report" });
      expect(submit).toBeDisabled();

      fireEvent.change(screen.getByLabelText("Details"), {
        target: { value: "  Unlawful footage that violates local law.  " },
      });
      fireEvent.change(screen.getByLabelText("Full name or organization"), {
        target: { value: "  Jane Doe  " },
      });
      fireEvent.change(screen.getByLabelText("Email address"), {
        target: { value: "  Jane@Example.org  " },
      });
      expect(submit).toBeDisabled();

      fireEvent.click(screen.getByLabelText(/I confirm in good faith/i));
      expect(submit).toBeEnabled();
      fireEvent.click(submit);

      await waitFor(() =>
        expect(apiFetch).toHaveBeenCalledWith("/reports", {
          method: "POST",
          body: JSON.stringify({
            kind,
            target_id: "x1",
            reason: "illegal_content",
            details: "Unlawful footage that violates local law.",
            good_faith_confirmed: true,
            anonymous_csam: false,
            reporter_name: "Jane Doe",
            reporter_email: "jane@example.org",
          }),
        })
      );
      expect(screen.getByRole("status")).toHaveTextContent(
        "A confirmation was sent to jane@example.org"
      );
      expect(apiFetch).toHaveBeenCalledTimes(1);
    }
  );
});
