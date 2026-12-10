import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, type Mock } from "vitest";

import { CloseEventDialog } from "./CloseEventDialog";
import { closeEvent } from "@/lib/events";
import type { EventDetail } from "@/types";

vi.mock("@/lib/events", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/events")>()),
  closeEvent: vi.fn(),
}));

const mockClose = closeEvent as unknown as Mock;

describe("CloseEventDialog", () => {
  it("names the row it closes: a geolocation", () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    expect(screen.getByRole("dialog", { name: "Close this geolocation" })).toBeInTheDocument();
    expect(screen.getByText("Close reason")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Close this geolocation" })
    ).toBeInTheDocument();
    expect(screen.getByText(/Closing takes this geolocation back/)).toBeInTheDocument();
  });

  it("names the row it closes: a draft", () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="detected"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    expect(screen.getByText("Close reason")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Close this draft" })
    ).toBeInTheDocument();
  });

  it("requires a non-empty reason before calling the API", () => {
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={() => {}}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Close this geolocation" }));
    expect(mockClose).not.toHaveBeenCalled();
    expect(
      screen.getByText("A reason is required to close this geolocation.")
    ).toBeInTheDocument();
  });

  it("sends the trimmed reason and reports the closed row", async () => {
    const closed = { id: "e1", status: "closed" } as EventDetail;
    mockClose.mockResolvedValue(closed);
    const onClosed = vi.fn();
    render(
      <CloseEventDialog
        eventId="e1"
        status="detected"
        onClosed={onClosed}
        onCancel={() => {}}
      />
    );
    fireEvent.change(screen.getByLabelText("Close reason"), {
      target: { value: "  AI-generated image  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Close this draft" }));
    await waitFor(() =>
      expect(mockClose).toHaveBeenCalledWith("e1", "AI-generated image")
    );
    await waitFor(() => expect(onClosed).toHaveBeenCalledWith(closed));
  });

  it("cancel dismisses without closing", () => {
    const onCancel = vi.fn();
    render(
      <CloseEventDialog
        eventId="e1"
        status="geolocated"
        onClosed={() => {}}
        onCancel={onCancel}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalled();
    expect(mockClose).not.toHaveBeenCalled();
  });
});
