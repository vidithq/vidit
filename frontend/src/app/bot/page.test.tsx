import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import BotGuidePage from "./page";

beforeEach(() => {
  authState.user = null;
  authState.loading = false;
});

describe("/bot", () => {
  it("holds one section per use, the account rule, and the replies", () => {
    const { container } = render(<BotGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Use @ViditBot on X" }),
    ).toBeInTheDocument();
    for (const id of ["account", "import", "assist", "replies"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
    for (const href of ["#import", "#assist"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("leaves what makes a draft to the import guide", () => {
    const { container } = render(<BotGuidePage />);

    expect(container.querySelector('a[href="/import#detection"]')).not.toBeNull();
  });

  it("surfaces the commands table, the extra-text footgun, and the no-account reply", () => {
    render(<BotGuidePage />);

    expect(
      screen.getByText(/Alone in a reply to someone else's post/),
    ).toBeInTheDocument();
    expect(screen.getByText("@ViditBot geolocate [clips] [note]")).toBeInTheDocument();
    expect(screen.getByText("@ViditBot prove <lat, lng> [clips] [note]")).toBeInTheDocument();
    expect(
      screen.getByText(/Always include the command with extra text:/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/geolocate east of the rail yard, camera faces north/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/receives one reply naming where to request an account/),
    ).toBeInTheDocument();
    expect(screen.getByText("Already published on Vidit:")).toBeInTheDocument();
  });

  it("shows the gated Assist guide link only when signed in", () => {
    const { container, rerender } = render(<BotGuidePage />);
    expect(container.querySelector('a[href="/guide/assist"]')).toBeNull();

    authState.user = userRow({ username: "analyst" });
    rerender(<BotGuidePage />);
    expect(container.querySelector('a[href="/guide/assist"]')).not.toBeNull();
  });
});
