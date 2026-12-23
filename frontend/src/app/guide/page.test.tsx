import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import GuideHubPage from "./page";

describe("/guide", () => {
  it("leads with the three-step onboarding track", () => {
    const { container } = render(<GuideHubPage />);

    expect(screen.getByRole("heading", { name: "Guides" })).toBeInTheDocument();
    for (const href of ["/guide/tour", "/guide/submit", "/methodology"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });

  it("links every public guide from the hub", () => {
    const { container } = render(<GuideHubPage />);

    for (const href of [
      "/guide/tour",
      "/guide/submit",
      "/methodology",
      "/import",
      "/bot",
      "/guide/assist",
      "/guide/records",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
