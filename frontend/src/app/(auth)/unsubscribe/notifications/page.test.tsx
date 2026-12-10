import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
import { navState } from "@/test/navigationStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import NotificationUnsubscribePage from "./page";

describe("NotificationUnsubscribePage", () => {
  beforeEach(() => {
    navState.search = "token=abc123.co_geolocator_invite.sig";
  });

  it("names the kind, turns nothing off until the reader confirms, then posts the token", async () => {
    apiFetch.mockResolvedValue(undefined);
    render(<NotificationUnsubscribePage />);

    expect(screen.getByText(/“Geolocator invitation”/)).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));

    expect(await screen.findByText("Email turned off")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith(
      "/notifications/unsubscribe?token=abc123.co_geolocator_invite.sig",
      { method: "POST" },
    );
  });

  it("reads as an incomplete link, with the way to Settings, when the token is missing", () => {
    navState.search = "";
    render(<NotificationUnsubscribePage />);

    expect(screen.getByRole("heading", { name: "Incomplete link" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(screen.queryByRole("button")).toBeNull();
  });
});
