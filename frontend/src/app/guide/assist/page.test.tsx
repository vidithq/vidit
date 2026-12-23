import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import AssistGuidePage from "./page";
import SHOTS from "../../_shots/shots.json";

describe("/guide/assist", () => {
  it("renders the overview, workspace steps, outcomes, and bot sections", () => {
    const { container } = render(<AssistGuidePage />);

    expect(screen.getByRole("heading", { name: "Run Assist on footage" })).toBeInTheDocument();
    for (const id of ["overview", "workspace", "outcomes", "bot"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
  });

  it("links /assist, the interactive tutorial, the bot guide, the submit guide, and privacy policy", () => {
    const { container } = render(<AssistGuidePage />);

    for (const href of ["/assist", "/assist?tour=1", "/bot#assist", "/guide/submit", "/privacy"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("numbers the Assist screenshots from shots.json", () => {
    render(<AssistGuidePage />);

    for (const shot of Object.values(SHOTS.assist)) {
      const figure = screen.getByAltText(shot.alt).closest("figure")!;
      const legend = within(figure).getAllByRole("listitem").map((li) => li.textContent);
      expect(legend).toEqual(shot.markers.map(({ name, note }, i) => `${i + 1}${name}${note}`));
    }
  });
});
