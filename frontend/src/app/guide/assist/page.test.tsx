import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import AssistGuidePage from "./page";

describe("/guide/assist", () => {
  it("renders the overview, workspace steps, outcomes, and bot sections", () => {
    const { container } = render(<AssistGuidePage />);

    expect(screen.getByRole("heading", { name: "Run Assist on footage" })).toBeInTheDocument();
    for (const id of ["overview", "workspace", "outcomes", "bot"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
  });

  it("links /assist, the bot guide, the submit guide, and privacy policy", () => {
    const { container } = render(<AssistGuidePage />);

    for (const href of ["/assist", "/bot#assist", "/guide/submit", "/privacy"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
