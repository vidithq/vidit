import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const resourcePaths: (string | null)[] = [];
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => {
    resourcePaths.push(path);
    return {
      data: path ? [{ id: "s1", name: "Alpha depot", kind: "depot", distance_m: 320 }] : null,
      error: null,
      loading: false,
      refetch: vi.fn(),
    };
  },
}));

import { LinkedSitesField, type SiteLinksDraft } from "./LinkedSitesField";

function makeDraft(overrides: Partial<SiteLinksDraft> = {}): SiteLinksDraft {
  return {
    links: [],
    setLinks: vi.fn(),
    loading: false,
    error: null,
    changed: false,
    missingEffect: false,
    save: vi.fn(async () => {}),
    ...overrides,
  };
}

beforeEach(() => {
  resourcePaths.length = 0;
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("LinkedSitesField", () => {
  it("starts collapsed without fetching nearby sites, expands on toggle, and collapses again", () => {
    render(<LinkedSitesField draft={makeDraft()} lat="48.1" lng="37.8" invalid={false} />);

    act(() => {
      vi.advanceTimersByTime(500);
    });
    const toggle = screen.getByRole("button", { name: "Linked sites" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("combobox", { name: "Search a site by name" })).toBeNull();
    expect(resourcePaths.every((p) => p === null)).toBe(true);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("combobox", { name: "Search a site by name" })).toBeInTheDocument();
    expect(resourcePaths.some((p) => p?.startsWith("/sites/suggestions"))).toBe(true);
    expect(screen.getByRole("button", { name: /Alpha depot/ })).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("combobox", { name: "Search a site by name" })).toBeNull();
  });

  it("opens automatically with a count when the draft already holds linked sites", () => {
    render(
      <LinkedSitesField
        draft={makeDraft({
          links: [{ site: { id: "s1", name: "Alpha depot", kind: "depot", media: null }, effect: "damage" }],
        })}
        lat="48.1"
        lng="37.8"
        invalid={false}
      />,
    );

    expect(screen.getByRole("button", { name: "Linked sites (1)" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByRole("link", { name: "Alpha depot" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Effect at Alpha depot" })).toHaveValue("Damage");
  });
});
