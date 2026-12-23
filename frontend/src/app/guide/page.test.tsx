import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const assistConfigState = { enabled: true };

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => assistConfigState,
}));

import GuideHubPage from "./page";

beforeEach(() => {
  assistConfigState.enabled = true;
});

describe("/guide", () => {
  it("leads with the three-step onboarding track and links each guide once", () => {
    const { container } = render(<GuideHubPage />);

    expect(screen.getByRole("heading", { name: "Guides" })).toBeInTheDocument();
    for (const href of [
      "/guide/tour",
      "/methodology",
      "/guide/submit",
      "/import",
      "/bot",
      "/guide/assist",
      "/guide/records",
    ]) {
      expect(container.querySelectorAll(`a[href="${href}"]`)).toHaveLength(1);
    }
  });

  it("offers opt-in launchers for the Submit and Assist interactive tutorials", () => {
    const { container } = render(<GuideHubPage />);

    for (const href of ["/submit?mode=single&tour=1", "/assist?tour=1"]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
    expect(container.querySelector('a[href="/map?tour=1"]')).toBeNull();
    expect(container.querySelector('a[href="/sites/new?tour=1"]')).toBeNull();
  });

  it("hides Assist guide and Assist tutorial launcher when Assist is disabled", () => {
    assistConfigState.enabled = false;
    const { container } = render(<GuideHubPage />);

    expect(container.querySelector('a[href="/guide/assist"]')).toBeNull();
    expect(container.querySelector('a[href="/assist?tour=1"]')).toBeNull();
    expect(container.querySelector('a[href="/submit?mode=single&tour=1"]')).not.toBeNull();
  });
});
