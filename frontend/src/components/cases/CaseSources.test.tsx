import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { source } from "@/test/eventDetail";
import { CaseSources } from "./CaseSources";

describe("CaseSources", () => {
  it("renders nothing when the case holds no sources", () => {
    const { container } = render(<CaseSources sources={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders read-only list items linking to each source page", () => {
    render(
      <CaseSources
        sources={[
          source({ id: "s1", title: "Depot drone clip", role: null }),
          source({ id: "s2", title: "Bridge dashcam", role: null }),
        ]}
      />,
    );

    expect(screen.getByRole("heading", { name: "Sources (2)" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Depot drone clip/ })).toHaveAttribute(
      "href",
      "/sources/s1",
    );
    expect(screen.getByRole("link", { name: /Bridge dashcam/ })).toHaveAttribute(
      "href",
      "/sources/s2",
    );
    expect(screen.queryByRole("button", { name: "Add source" })).toBeNull();
  });
});
