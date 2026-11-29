import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { authState, resetAuthStub } from "@/test/authStub";
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { navState, push, resetNavigationStub } from "@/test/navigationStub";
vi.mock("next/navigation", () => import("@/test/navigationStub"));

vi.mock("@/lib/users", () => ({
  followUser: vi.fn(),
  unfollowUser: vi.fn(),
}));

import { followUser, unfollowUser } from "@/lib/users";
import { userRow } from "@/test/auth";
import FollowButton from "./FollowButton";

beforeEach(() => {
  resetAuthStub();
  resetNavigationStub();
  push.mockReset();
  authState.user = userRow({ username: "bob" });
  navState.pathname = "/profile/ana";
  vi.mocked(followUser).mockReset();
  vi.mocked(unfollowUser).mockReset();
});

describe("FollowButton", () => {
  it("shows 'Couldn't follow, try again' and rolls back when follow fails", async () => {
    vi.mocked(followUser).mockRejectedValueOnce(new Error("boom"));
    const onChange = vi.fn();

    render(<FollowButton username="ana" initialFollowing={false} onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Follow" }));

    expect(onChange).toHaveBeenNthCalledWith(1, true);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't follow, try again");
    await waitFor(() => expect(screen.getByRole("button", { name: "Follow" })).toBeInTheDocument());
    expect(onChange).toHaveBeenNthCalledWith(2, false);
  });

  it("shows 'Couldn't unfollow, try again' and rolls back when unfollow fails", async () => {
    vi.mocked(unfollowUser).mockRejectedValueOnce(new Error("boom"));
    const onChange = vi.fn();

    render(<FollowButton username="ana" initialFollowing onChange={onChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Following" }));

    expect(onChange).toHaveBeenNthCalledWith(1, false);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't unfollow, try again");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Following" })).toBeInTheDocument(),
    );
    expect(onChange).toHaveBeenNthCalledWith(2, true);
  });

  it("redirects signed-out clicks to login without calling follow APIs", () => {
    authState.user = null;
    render(<FollowButton username="ana" initialFollowing={false} />);

    fireEvent.click(screen.getByRole("button", { name: "Follow" }));

    expect(push).toHaveBeenCalledWith("/login?next=%2Fprofile%2Fana");
    expect(followUser).not.toHaveBeenCalled();
    expect(unfollowUser).not.toHaveBeenCalled();
  });
});
