import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

import SubmitGuidePage from "./page";

describe("/guide/submit", () => {
  it("renders the preparation, statuses, and post-publish sections", () => {
    const { container } = render(<SubmitGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Publish and review drafts" }),
    ).toBeInTheDocument();
    for (const id of ["prepare", "statuses", "after-publish"]) {
      expect(container.querySelector(`h2#${id}`)).not.toBeNull();
    }
    for (const required of [
      "Title",
      "Source file",
      "Source URL",
      "Coordinates",
      "Conflict",
      "Proof",
    ]) {
      expect(screen.getByText(required)).toBeInTheDocument();
    }
  });

  it("links the submit form, interactive tutorial, methodology, import, records, and tour guides", () => {
    const { container } = render(<SubmitGuidePage />);

    for (const href of [
      "/submit?mode=single",
      "/submit?mode=single&tour=1",
      "/methodology",
      "/import",
      "/guide/records#sources",
      "/guide/tour#working-with-others",
    ]) {
      expect(container.querySelector(`a[href="${href}"]`)).not.toBeNull();
    }
  });
});
