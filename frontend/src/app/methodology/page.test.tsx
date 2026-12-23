import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { push } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import MethodologyPage from "./page";

beforeEach(() => {
  authState.user = null;
  authState.loading = false;
  push.mockClear();
});

describe("/methodology", () => {
  it("explains the six proof steps and clarifies discs 1 to 4 on the example", () => {
    render(<MethodologyPage />);

    expect(screen.getByRole("heading", { name: "Building a proof" })).toBeInTheDocument();
    expect(screen.getByText(/Numbers 1 to 4 on the image mark the first four steps/i)).toBeInTheDocument();
    expect(screen.getByText(/requires at least one annotated image in Proof/i)).toBeInTheDocument();
  });

  it("hides gated guide links when signed out and shows them when signed in", () => {
    const { container, rerender } = render(<MethodologyPage />);
    expect(container.querySelector('a[href="/guide/submit"]')).toBeNull();
    expect(container.querySelector('a[href="/guide/records#sources"]')).toBeNull();

    authState.user = userRow({ username: "analyst" });
    rerender(<MethodologyPage />);
    expect(container.querySelector('a[href="/guide/submit"]')).not.toBeNull();
    expect(container.querySelector('a[href="/guide/records#sources"]')).not.toBeNull();
  });

  it("falls back to / when signed out and /guide when signed in on Back", () => {
    const { rerender } = render(<MethodologyPage />);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(push).toHaveBeenLastCalledWith("/");

    authState.user = userRow({ username: "analyst" });
    rerender(<MethodologyPage />);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(push).toHaveBeenLastCalledWith("/guide");
  });
});
