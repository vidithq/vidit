import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import GuideHubPage from "./page";

describe("/guide", () => {
  it("leads with the three-step onboarding track and links each guide once", () => {
    const { container } = render(<GuideHubPage />);

    expect(screen.getByRole("heading", { name: "Guides" })).toBeInTheDocument();
    for (const href of [
      "/guide/tour",
      "/guide/submit",
      "/methodology",
      "/import",
      "/bot",
      "/guide/assist",
      "/guide/records",
    ]) {
      expect(container.querySelectorAll(`a[href="${href}"]`)).toHaveLength(1);
    }
  });

  it("offers direct launchers for all four interactive tutorials", () => {
    const { container } = render(<GuideHubPage />);

    for (const href of [
      "/map?tour=1",
      "/submit?mode=single&tour=1",
      "/assist?tour=1",
      "/sites/new?tour=1",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
