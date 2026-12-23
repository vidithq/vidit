import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import SubmitGuidePage from "./page";
import SHOTS from "../../_shots/shots.json";

describe("/guide/submit", () => {
  it("renders the preparation, step-by-step, and post-publish sections", () => {
    const { container } = render(<SubmitGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Publish your first geolocation" }),
    ).toBeInTheDocument();
    for (const id of ["prepare", "steps", "after-publish"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
  });

  it("links the submit form, methodology, import, and records guides", () => {
    const { container } = render(<SubmitGuidePage />);

    for (const href of [
      "/submit?mode=single",
      "/submit?mode=single&tour=1",
      "/methodology",
      "/import",
      "/guide/records#sources",
      "/guide/records#sites",
      "/guide/tour#working-with-others",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("numbers the submit form screenshot from shots.json", () => {
    render(<SubmitGuidePage />);

    const shot = SHOTS.submit.form;
    const figure = screen.getByAltText(shot.alt).closest("figure")!;
    const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
    expect(legend).toEqual(shot.markers.map(({ name, note }, i) => `${i + 1}${name}${note}`));
  });
});
