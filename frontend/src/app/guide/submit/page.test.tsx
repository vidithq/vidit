import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import SubmitGuidePage from "./page";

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
      "/methodology",
      "/import",
      "/guide/records",
      "/guide/records#sites",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
