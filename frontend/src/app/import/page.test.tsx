import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { redirect } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import ImportGuidePage from "./page";
import ArchiveGuideRedirect from "../archive/page";

beforeEach(() => {
  authState.user = null;
  authState.loading = false;
});

describe("/import", () => {
  it("leads with the four entry sections in matching order and holds the detection reference", () => {
    const { container } = render(<ImportGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Import your work" }),
    ).toBeInTheDocument();

    const sectionIds = Array.from(container.querySelectorAll("h2[id]")).map((h) => h.id);
    expect(sectionIds).toEqual(["archive", "paste", "bot", "osa", "detection"]);

    const tileHrefs = Array.from(container.querySelectorAll('a[href^="#"]')).map((a) =>
      a.getAttribute("href"),
    );
    expect(tileHrefs).toEqual(["#archive", "#paste", "#bot", "#osa"]);
  });

  it("states the coordinate rule at the one hop the bot and the paste read", () => {
    render(<ImportGuidePage />);

    expect(
      screen.getByText(/your own post it\s+directly replies to/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/climbs up to three of your own\s+parent posts/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/stitches full self threads/i),
    ).toBeInTheDocument();
  });

  it("annotates a typical post, numbering each part the detection reads", () => {
    const { container } = render(<ImportGuidePage />);

    const figure = container.querySelector("figure")!;
    const legend = within(figure).getAllByRole("listitem");
    expect(legend).toHaveLength(5);
    const post = figure.firstElementChild!;
    for (let n = 1; n <= legend.length; n++) {
      expect(within(post as HTMLElement).getByText(String(n))).toBeInTheDocument();
    }
  });

  it("leaves the bot's formats, replies and commands to the bot guide", () => {
    const { container } = render(<ImportGuidePage />);

    const section = container.querySelector("#bot")!.closest("section")!;
    expect(section.querySelector('a[href="/bot"]')).not.toBeNull();
  });

  it("shows the gated submit statuses link only when signed in", () => {
    const { container, rerender } = render(<ImportGuidePage />);
    expect(container.querySelector('a[href="/guide/submit#statuses"]')).toBeNull();

    authState.user = userRow({ username: "analyst" });
    rerender(<ImportGuidePage />);
    expect(container.querySelector('a[href="/guide/submit#statuses"]')).not.toBeNull();
  });
});

describe("the absorbed guide route", () => {
  it("/archive redirects into the import guide", () => {
    redirect.mockClear();
    ArchiveGuideRedirect();
    expect(redirect).toHaveBeenCalledWith("/import#archive");
  });
});
