import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { User } from "@/types";
import { userRow } from "@/test/auth";
import GuideLayout from "./layout";

const auth = vi.hoisted(() => ({
  user: null as User | null,
  loading: false,
}));

vi.mock("@/hooks/useRequireAuth", () => ({
  useRequireAuth: () => auth,
}));

beforeEach(() => {
  auth.user = userRow({ username: "analyst" });
  auth.loading = false;
});

describe("GuideLayout", () => {
  it("renders guide children when signed in", () => {
    render(
      <GuideLayout>
        <p>Guide body</p>
      </GuideLayout>,
    );

    expect(screen.getByText("Guide body")).toBeInTheDocument();
  });

  it("holds back guide children while signed out or loading", () => {
    auth.user = null;
    const { rerender } = render(
      <GuideLayout>
        <p>Guide body</p>
      </GuideLayout>,
    );

    expect(screen.queryByText("Guide body")).toBeNull();

    auth.user = userRow({ username: "analyst" });
    auth.loading = true;
    rerender(
      <GuideLayout>
        <p>Guide body</p>
      </GuideLayout>,
    );

    expect(screen.queryByText("Guide body")).toBeNull();
  });
});
