import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/test/apiStub";
import { userRow } from "@/test/auth";
import { authState, refresh, resetAuthStub } from "@/test/authStub";
import { navState, push, replace, resetNavigationStub } from "@/test/navigationStub";

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { ApiError } from "@/lib/api";
import ConfirmRegistrationPage from "./page";

describe("ConfirmRegistrationPage", () => {
  beforeEach(() => {
    resetAuthStub();
    resetNavigationStub();
    push.mockClear();
    replace.mockClear();
    navState.search = "token=a-valid-looking-token";
  });

  it("redirects to Guides after confirmation and keeps a fallback link", async () => {
    apiFetch.mockResolvedValue({});
    refresh.mockResolvedValue(undefined);
    render(<ConfirmRegistrationPage />);

    expect(await screen.findByText("Account confirmed")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith(
      "/auth/confirm-registration",
      expect.objectContaining({ method: "POST" }),
    );
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(replace).toHaveBeenCalledWith("/guide");
    expect(push).not.toHaveBeenCalled();
    expect(
      screen.getByRole("link", { name: "Open Guides" }),
    ).toHaveAttribute("href", "/guide");
  });

  it("reads a refused token as expired or invalid, with the way to a new link", async () => {
    apiFetch.mockRejectedValue(
      new ApiError("Invalid or expired confirmation link.", 400, "invalid_or_expired_token"),
    );
    render(<ConfirmRegistrationPage />);

    expect(await screen.findByText("Link expired or invalid")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Get a new confirmation link" })).toHaveAttribute(
      "href",
      "/resend-confirmation",
    );
    expect(screen.queryByRole("link", { name: "Open Guides" })).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it.each([null, "abc"])("refuses the token %s without calling the API", (token) => {
    navState.search = token ? `token=${token}` : "";
    render(<ConfirmRegistrationPage />);

    expect(screen.getByText("Link expired or invalid")).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("offers Retry when Vidit does not answer, and confirms on the retry", async () => {
    const noAnswer = { title: "Vidit does not respond", message: "Check your connection, then retry.", fields: {} };
    apiFetch.mockRejectedValueOnce(new ApiError("Vidit does not respond.", 0, null, false, noAnswer));
    apiFetch.mockResolvedValueOnce({});
    refresh.mockResolvedValue(undefined);
    render(<ConfirmRegistrationPage />);

    expect(await screen.findByText("Vidit does not respond")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Account confirmed")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(replace).toHaveBeenCalledWith("/guide");
  });

  it("shows Already signed in when revisiting without a token while authenticated", () => {
    authState.user = userRow({ username: "ana" });
    navState.search = "";
    render(<ConfirmRegistrationPage />);

    expect(screen.getByText("Already signed in")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open map" })).toHaveAttribute("href", "/map");
    expect(screen.getByRole("link", { name: "Open Guides" })).toHaveAttribute(
      "href",
      "/guide",
    );
    expect(screen.queryByText("Link expired or invalid")).toBeNull();
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("shows Already signed in when a spent token is opened while authenticated", async () => {
    authState.user = userRow({ username: "ana" });
    apiFetch.mockRejectedValue(
      new ApiError("Invalid or expired confirmation link.", 400, "invalid_or_expired_token"),
    );
    render(<ConfirmRegistrationPage />);

    expect(await screen.findByText("Already signed in")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open map" })).toHaveAttribute("href", "/map");
    expect(screen.queryByText("Link expired or invalid")).toBeNull();
  });

  it("waits for auth resolution before flagging a missing token as invalid", () => {
    authState.loading = true;
    navState.search = "";
    render(<ConfirmRegistrationPage />);

    expect(screen.getByText("Confirming your account…")).toBeInTheDocument();
    expect(screen.queryByText("Link expired or invalid")).toBeNull();
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
