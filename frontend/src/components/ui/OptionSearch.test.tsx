import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { OptionSearch } from "./OptionSearch";

const KINDS = [
  { value: "drone", label: "Drone" },
  { value: "satellite", label: "Satellite" },
  { value: "article", label: "Article" },
];

function Host({
  single = false,
  clearable = false,
  suggestions,
  includeEnded,
}: {
  single?: boolean;
  clearable?: boolean;
  suggestions?: { value: string; label: string }[];
  includeEnded?: { isEnded: (value: string) => boolean; label: string };
}) {
  const [selected, setSelected] = useState<string[]>([]);
  return (
    <OptionSearch
      aria-label="Kind"
      placeholder="Search kinds"
      options={KINDS}
      selected={selected}
      onChange={setSelected}
      single={single}
      clearable={clearable}
      suggestions={suggestions}
      includeEnded={includeEnded}
    />
  );
}

const field = () => screen.getByRole("combobox", { name: "Kind" });
const optionNames = () => screen.queryAllByRole("option").map((o) => o.textContent);

function pick(label: string) {
  fireEvent.focus(field());
  fireEvent.click(screen.getByRole("option", { name: label }));
}

describe("<OptionSearch>", () => {
  it("lists every option on focus, narrows them as you type, and says when none matches", () => {
    render(<Host />);
    fireEvent.focus(field());
    expect(optionNames()).toEqual(["Drone", "Satellite", "Article"]);
    fireEvent.change(field(), { target: { value: "SAT" } });
    expect(optionNames()).toEqual(["Satellite"]);
    fireEvent.change(field(), { target: { value: "zz" } });
    expect(screen.getByRole("status")).toHaveTextContent("No match.");
  });

  it("closes after a pick and shows the picks under the field, each removable", () => {
    render(<Host />);
    pick("Drone");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    pick("Article");
    expect(screen.getByRole("button", { name: "Remove Drone" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove Drone" }));
    expect(screen.queryByRole("button", { name: "Remove Drone" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove Article" })).toBeInTheDocument();
  });

  it("keeps one pick in single mode directly inside the input without a pill row", () => {
    render(<Host single />);
    pick("Drone");
    expect(field()).toHaveValue("Drone");
    expect(screen.queryByRole("button", { name: "Remove Drone" })).not.toBeInTheDocument();
    pick("Satellite");
    expect(field()).toHaveValue("Satellite");
    expect(screen.queryByText("Satellite")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Satellite" })).not.toBeInTheDocument();
  });

  it("clears a single pick when clearable, and restores the pick on blur when nothing new is chosen", () => {
    render(<Host single clearable />);
    pick("Drone");
    expect(field()).toHaveValue("Drone");

    fireEvent.focus(field());
    expect(field()).toHaveValue("");
    fireEvent.change(field(), { target: { value: "art" } });
    fireEvent.blur(field());
    expect(field()).toHaveValue("Drone");

    fireEvent.click(screen.getByRole("button", { name: "Remove Drone" }));
    expect(field()).toHaveValue("");
    expect(screen.queryByRole("button", { name: "Remove Drone" })).not.toBeInTheDocument();
  });

  it("hides the includeEnded switch at rest, reveals it when open, and keeps it visible while on", () => {
    render(
      <Host
        includeEnded={{
          isEnded: (v) => v === "article",
          label: "Include archived kinds",
        }}
      />,
    );
    const toggle = () => screen.queryByRole("switch", { name: "Include archived kinds" });
    expect(toggle()).not.toBeInTheDocument();

    fireEvent.focus(field());
    expect(optionNames()).toEqual(["Drone", "Satellite"]);
    expect(toggle()).toBeInTheDocument();

    fireEvent.click(toggle()!);
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    expect(optionNames()).toEqual(["Drone", "Satellite", "Article"]);

    fireEvent.blur(field());
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(toggle()).toBeInTheDocument();

    fireEvent.click(toggle()!);
    expect(toggle()).not.toBeInTheDocument();
  });
});

describe("<OptionSearch> suggestions", () => {
  it("hides suggestion pills once any value is selected and shows them again when cleared", () => {
    render(<Host suggestions={KINDS} />);
    expect(screen.getByRole("group", { name: "Suggested kind" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add Drone" }));
    expect(screen.queryByRole("group", { name: "Suggested kind" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove Drone" }));
    expect(screen.getByRole("group", { name: "Suggested kind" })).toBeInTheDocument();
  });

  it("keeps the suggestions to two lines of the field's width, hiding the rest", () => {
    // Two pills to a 28px line: the fifth wraps onto a third line.
    vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(function (this: HTMLElement) {
      const index = Number(this.textContent?.match(/kind (\d)/)?.[1] ?? 0);
      return Math.floor(index / 2) * 28;
    });
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(20);
    const kinds = [0, 1, 2, 3, 4].map((i) => ({ value: `k${i}`, label: `kind ${i}` }));
    render(
      <OptionSearch
        aria-label="Kind"
        placeholder="Search kinds"
        options={kinds}
        suggestions={kinds}
        selected={[]}
        onChange={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "Add kind 3" })).not.toHaveClass("invisible");
    expect(screen.getByRole("button", { name: "Add kind 4" })).toHaveClass("invisible");
    expect(screen.getByRole("group", { name: "Suggested kind" })).toHaveStyle({ maxHeight: "48px" });
    vi.restoreAllMocks();
  });

  it("measures line height relative to the suggestion row when offsetParent is an ancestor", () => {
    const ancestor = document.createElement("div");
    vi.spyOn(HTMLElement.prototype, "offsetParent", "get").mockReturnValue(ancestor);
    vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(function (
      this: HTMLElement,
    ) {
      if (this.getAttribute("role") === "group") return 200;
      const index = Number(this.textContent?.match(/kind (\d)/)?.[1] ?? 0);
      return 200 + Math.floor(index / 2) * 28;
    });
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(20);
    const kinds = [0, 1, 2, 3, 4].map((i) => ({ value: `k${i}`, label: `kind ${i}` }));
    try {
      render(
        <OptionSearch
          aria-label="Kind"
          placeholder="Search kinds"
          options={kinds}
          suggestions={kinds}
          selected={[]}
          onChange={() => {}}
        />,
      );
      expect(screen.getByRole("button", { name: "Add kind 3" })).not.toHaveClass("invisible");
      expect(screen.getByRole("button", { name: "Add kind 4" })).toHaveClass("invisible");
      expect(screen.getByRole("group", { name: "Suggested kind" })).toHaveClass("relative");
      expect(screen.getByRole("group", { name: "Suggested kind" })).toHaveStyle({ maxHeight: "48px" });
    } finally {
      vi.restoreAllMocks();
    }
  });
});
