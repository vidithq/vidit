import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Callout } from "./Callout";

describe("Callout", () => {
  it("renders warning styling, supports custom element and role, and merges classes", () => {
    render(
      <Callout as="p" tone="warning" role="status" className="text-xs">
        Check before saving.
      </Callout>,
    );

    const node = screen.getByRole("status");
    expect(node.tagName).toBe("P");
    expect(node).toHaveTextContent("Check before saving.");
    expect(node.className).toContain("border-amber-500/30");
    expect(node.className).toContain("text-xs");
  });
});
