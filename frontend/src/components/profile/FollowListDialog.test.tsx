import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetchPage } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

import { ApiError } from "@/lib/api";
import { readResponse } from "@/lib/errors";
import type { AuthorRef } from "@/types";
import { FollowListDialog } from "./FollowListDialog";

const ALICE: AuthorRef = { id: "u1", username: "alice", avatar_url: "https://cdn.example/alice.jpg" };
const BOB: AuthorRef = { id: "u2", username: "bob", avatar_url: null };
const CARA: AuthorRef = { id: "u3", username: "cara", avatar_url: null };

describe("FollowListDialog", () => {
  beforeEach(() => {
    apiFetchPage.mockReset();
  });

  it("shows loading, then renders rows linking to each profile", async () => {
    let resolvePage: (value: { items: AuthorRef[]; nextCursor: string | null }) => void = () => {};
    apiFetchPage.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvePage = resolve;
        }),
    );

    const onClose = vi.fn();
    render(<FollowListDialog username="ana" initialTab="followers" onClose={onClose} />);

    expect(screen.getByRole("dialog", { name: "ana connections" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Followers" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Following" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    expect(apiFetchPage).toHaveBeenCalledWith(
      "/users/ana/followers?limit=20",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    resolvePage({ items: [ALICE, BOB], nextCursor: null });

    const aliceLink = await screen.findByRole("link", { name: "alice" });
    expect(aliceLink).toHaveAttribute("href", "/profile/alice");
    expect(screen.getByRole("link", { name: "bob" })).toHaveAttribute("href", "/profile/bob");
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();

    fireEvent.click(aliceLink);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("switches between Followers and Following tabs", async () => {
    apiFetchPage.mockImplementation(async (path: string) => ({
      items: path.includes("/following") ? [CARA] : [ALICE],
      nextCursor: null,
    }));

    render(<FollowListDialog username="ana" initialTab="following" onClose={vi.fn()} />);

    expect(screen.getByRole("button", { name: "Following" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByRole("link", { name: "cara" })).toHaveAttribute("href", "/profile/cara");

    fireEvent.click(screen.getByRole("button", { name: "Followers" }));
    expect(screen.getByRole("button", { name: "Followers" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByRole("link", { name: "alice" })).toHaveAttribute("href", "/profile/alice");
  });

  it("paginates with Show more using the Link cursor", async () => {
    apiFetchPage
      .mockResolvedValueOnce({ items: [ALICE, BOB], nextCursor: "cursor-1" })
      .mockResolvedValueOnce({ items: [CARA], nextCursor: null });

    render(<FollowListDialog username="ana" initialTab="followers" onClose={vi.fn()} />);

    await screen.findByRole("link", { name: "alice" });
    const showMore = screen.getByRole("button", { name: "Show more" });
    fireEvent.click(showMore);

    expect(apiFetchPage).toHaveBeenLastCalledWith(
      "/users/ana/followers?limit=20&cursor=cursor-1",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    expect(await screen.findByRole("link", { name: "cara" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "alice" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Show more" })).toBeNull());
  });

  it("shows empty states for each tab when 0 users match", async () => {
    apiFetchPage.mockResolvedValue({ items: [], nextCursor: null });

    render(<FollowListDialog username="ana" initialTab="followers" onClose={vi.fn()} />);
    expect(await screen.findByText("No followers yet.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Following" }));
    expect(await screen.findByText("Not following anyone yet.")).toBeInTheDocument();
  });

  it("shows an error notice with Retry and refetches on Retry", async () => {
    apiFetchPage
      .mockRejectedValueOnce(
        new ApiError("Server error", 500, null, false, readResponse(500, null, null).error),
      )
      .mockResolvedValueOnce({ items: [ALICE], nextCursor: null });

    render(<FollowListDialog username="ana" initialTab="followers" onClose={vi.fn()} />);

    const retry = await screen.findByRole("button", { name: "Retry" });
    fireEvent.click(retry);
    expect(await screen.findByRole("link", { name: "alice" })).toBeInTheDocument();
  });

  it("closes on Close button, Escape key, and backdrop click", async () => {
    apiFetchPage.mockResolvedValue({ items: [], nextCursor: null });
    const onClose = vi.fn();

    render(<FollowListDialog username="ana" initialTab="followers" onClose={onClose} />);
    await screen.findByText("No followers yet.");

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.click(screen.getByRole("dialog", { name: "ana connections" }));

    expect(onClose).toHaveBeenCalledTimes(3);
  });
});
