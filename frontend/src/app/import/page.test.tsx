import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { redirect } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import ImportGuidePage from "./page";
import ArchiveGuideRedirect from "../archive/page";
import SHOTS from "../_shots/shots.json";

beforeEach(() => {
  authState.user = null;
  authState.loading = false;
});

describe("/import", () => {
  it("states the conditions once and holds one section per entry", () => {
    const { container } = render(<ImportGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Import your work" }),
    ).toBeInTheDocument();
    for (const heading of [
      "What makes a draft",
      "What the draft carries",
      "Tag @ViditBot on X",
      "Paste a post URL on Vidit",
      "Upload your X archive",
      "Import an OSA file",
    ]) {
      expect(
        screen.getAllByRole("heading", { name: heading }).length,
      ).toBeGreaterThan(0);
    }

    // The anchors the redirect stubs and import panels target.
    for (const id of ["detection", "bot", "paste", "archive", "osa"]) {
      expect(container.querySelector(`#${id}`)).not.toBeNull();
    }
  });

  it("opens on a chooser linking the four entry sections", () => {
    // The chooser is the first action: each tile must resolve to its section.
    const { container } = render(<ImportGuidePage />);

    for (const [href, title] of [
      ["#archive", "Upload your X archive"],
      ["#bot", "Tag @ViditBot on X"],
      ["#paste", "Paste a post URL"],
      ["#osa", "Import an OSA file"],
    ]) {
      const tile = container.querySelector(`a[href="${href}"]`);
      expect(tile).not.toBeNull();
      expect(tile?.textContent).toContain(title);
    }
  });

  it("numbers the Submit mode selector from the marker list the capture script reads", () => {
    render(<ImportGuidePage />);

    const shot = SHOTS.import["submit-modes"];
    const figure = screen.getByAltText(shot.alt).closest("figure")!;
    const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
    expect(legend).toEqual(shot.markers.map(({ name, note }, i) => `${i + 1}${name}${note}`));
    expect(within(figure).getByText(/@ViditBot needs no form/)).toBeInTheDocument();
  });

  it("states the coordinate rule at the one hop the bot and the paste read", () => {
    // Two entries read the post plus its direct reply parent only, so a "same thread" rule would mislead; only the bare tag reads further and only the archive reads a whole self thread.
    render(<ImportGuidePage />);

    expect(
      screen.getByText(/your own post it directly replies to/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/says nothing but @ViditBot points at the thread above/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/the only entry that stitches full self\s+threads/i),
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

  it("shows the gated tour lifecycle link only when signed in", () => {
    const { container, rerender } = render(<ImportGuidePage />);
    expect(container.querySelector('a[href="/guide/tour#statuses"]')).toBeNull();

    authState.user = userRow({ username: "analyst" });
    rerender(<ImportGuidePage />);
    expect(container.querySelector('a[href="/guide/tour#statuses"]')).not.toBeNull();
  });
});

describe("the absorbed guide route", () => {
  it("/archive redirects into the import guide", () => {
    redirect.mockClear();
    ArchiveGuideRedirect();
    expect(redirect).toHaveBeenCalledWith("/import#archive");
  });
});
