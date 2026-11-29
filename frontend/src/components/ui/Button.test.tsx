import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ACTION_ICONS, Button } from "./Button";

describe("<Button action>", () => {
  it("leads the label with the action's icon", () => {
    const { container } = render(<Button action="approve">Approve</Button>);
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(container.querySelector("button > svg")).toHaveClass("lucide-stamp");
  });

  it("holds one icon per action", () => {
    const icons = Object.values(ACTION_ICONS);
    expect(new Set(icons).size).toBe(icons.length);
  });
});
