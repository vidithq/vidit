import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Input, Select, Textarea } from "./Input";

describe("invalid", () => {
  it("marks an input, a select and a textarea invalid for assistive tech", () => {
    render(
      <>
        <Input aria-label="Name" invalid />
        <Select aria-label="Kind" invalid defaultValue="">
          <option value="">Pick</option>
        </Select>
        <Textarea aria-label="Bio" invalid />
      </>,
    );
    expect(screen.getByRole("textbox", { name: "Name" })).toBeInvalid();
    expect(screen.getByRole("combobox", { name: "Kind" })).toBeInvalid();
    expect(screen.getByRole("textbox", { name: "Bio" })).toBeInvalid();
  });

  it("leaves a valid field unmarked", () => {
    render(
      <>
        <Select aria-label="Kind" defaultValue="">
          <option value="">Pick</option>
        </Select>
        <Textarea aria-label="Bio" />
      </>,
    );
    expect(screen.getByRole("combobox", { name: "Kind" })).not.toHaveAttribute("aria-invalid");
    expect(screen.getByRole("textbox", { name: "Bio" })).not.toHaveAttribute("aria-invalid");
  });
});
