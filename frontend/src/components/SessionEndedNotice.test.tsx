import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState, dismissSessionEnded } from "@/test/authStub";
import { navState } from "@/test/navigationStub";

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import SessionEndedNotice from "./SessionEndedNotice";

describe("<SessionEndedNotice>", () => {
  beforeEach(() => {
    authState.user = null;
    authState.sessionEnded = true;
    navState.pathname = "/events/e1";
  });

  it("says the session ended and links to sign in, back to this page", () => {
    render(<SessionEndedNotice />);
    expect(screen.getByRole("alert")).toHaveTextContent("Your session ended. Sign in again.");
    expect(screen.getByRole("link", { name: "Sign in again" })).toHaveAttribute(
      "href",
      "/login?next=%2Fevents%2Fe1",
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(dismissSessionEnded).toHaveBeenCalled();
  });

  it("says the session ended on the sign-in page, with no link to it", () => {
    navState.pathname = "/login";
    render(<SessionEndedNotice />);
    expect(screen.getByRole("alert")).toHaveTextContent(/^Your session ended\.$/);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("stays hidden while no session ended, once signed in again, and on the other auth pages", () => {
    authState.sessionEnded = false;
    const { rerender } = render(<SessionEndedNotice />);
    expect(screen.queryByRole("alert")).toBeNull();
    authState.sessionEnded = true;
    authState.user = userRow({ id: "u1" });
    rerender(<SessionEndedNotice />);
    expect(screen.queryByRole("alert")).toBeNull();
    authState.user = null;
    navState.pathname = "/register";
    rerender(<SessionEndedNotice />);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
