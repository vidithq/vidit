import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AssistConfirmDialog } from "./AssistConfirmDialog";

describe("AssistConfirmDialog", () => {
  it("renders the three geolocate rows and triggers confirm and cancel", () => {
    const onClose = vi.fn();
    const onConfirm = vi.fn();
    render(
      <AssistConfirmDialog
        mode="geolocate"
        remaining={3}
        submitting={false}
        error={null}
        onClose={onClose}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.getByText("Start public geolocation run?")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Source, context, search area, and result are visible to everyone and listed on your profile.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Results can be incomplete or wrong; verify the proof before publishing to the map.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Uses 1 of 3 geolocate runs left today (typically takes 4 to 8 min)."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledOnce();

    fireEvent.click(screen.getByRole("button", { name: "Confirm and start" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("adapts title, visibility copy, singular quota, and error display for proof runs", () => {
    render(
      <AssistConfirmDialog
        mode="prove"
        remaining={1}
        submitting={false}
        error="Daily limit reached."
        onClose={() => {}}
        onConfirm={() => {}}
      />,
    );

    expect(screen.getByText("Start public proof run?")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Source, context, target location, and result are visible to everyone and listed on your profile.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Uses 1 of 1 proof run left today (typically takes 4 to 8 min).")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Daily limit reached.");
  });

  it("shows admin-only visibility copy when isAdmin is true", () => {
    render(
      <AssistConfirmDialog
        mode="geolocate"
        remaining={5}
        isAdmin
        submitting={false}
        error={null}
        onClose={() => {}}
        onConfirm={() => {}}
      />,
    );

    expect(screen.getByText("Start admin geolocation run?")).toBeInTheDocument();
    expect(screen.getByText("Admin only")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Visible only to site administrators, hidden from public profiles and non-admin visitors.",
      ),
    ).toBeInTheDocument();
  });
});
