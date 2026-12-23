import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import AssistGuidePage from "./page";

describe("/guide/assist", () => {
  it("renders the overview, workspace steps, outcomes, and next steps sections", () => {
    const { container } = render(<AssistGuidePage />);

    expect(screen.getByRole("heading", { name: "Run Assist on footage" })).toBeInTheDocument();
    for (const id of ["overview", "workspace", "outcomes", "bot"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
    expect(screen.getByText(/Public immediately:/)).toBeInTheDocument();
    expect(screen.getByText(/00:00 UTC/)).toBeInTheDocument();
    expect(screen.getByText(/Open in Submit/)).toBeInTheDocument();
  });

  it("links /assist, the interactive tutorial, the bot guide, the submit guide, and privacy policy", () => {
    const { container } = render(<AssistGuidePage />);

    for (const href of ["/assist", "/assist?tour=1", "/bot#assist", "/guide/submit", "/privacy"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
