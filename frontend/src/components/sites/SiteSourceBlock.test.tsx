import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SourceBlocks } from "@/components/sources/SourceBlock";
import { siteSource } from "@/test/site";
import { siteSourceExtras } from "./SiteSourceBlock";

function source(id: string, capturedAt: string, author: string) {
  return siteSource({
    id,
    captured_at: capturedAt,
    provider: { id: "copernicus_browser", name: "Copernicus Browser", credit: "", help: "", group: "accepted" },
    author: { id: author, username: author, avatar_url: null },
  });
}

describe("siteSourceExtras", () => {
  const sources = [source("a", "2026-09-07T10:30:00Z", "mira"), source("b", "2026-06-18T10:30:00Z", "rhea")];

  function renderHistory(shownId: string, onShow = vi.fn()) {
    render(
      <SourceBlocks
        sources={sources}
        alt="Depot"
        extras={(i) => siteSourceExtras({ source: i, contour: null, shown: i.id === shownId, onShow })}
      />,
    );
    return onShow;
  }

  it("renders each source as the event page's source block in the Sources row", () => {
    renderHistory("a");
    expect(screen.getByText("Sources (2)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next source" })).toBeInTheDocument();
    const block = screen.getByRole("region", { name: "Source of 7 Sept 2026" });
    for (const label of ["Role", "Capture device", "Captured", "Provider", "Filed"]) {
      expect(within(block).getByText(label)).toBeInTheDocument();
    }
  });

  it("marks the source on show as a pressed icon button and offers the others to the map", () => {
    const onShow = renderHistory("a");
    const shown = screen.getByRole("region", { name: "Source of 7 Sept 2026" });
    const activeButton = within(shown).getByRole("button", { name: "On the map" });
    expect(activeButton).toHaveAttribute("aria-pressed", "true");
    expect(within(shown).queryByText("On the map")).toBeNull();
    const other = screen.getByRole("region", { name: "Source of 18 Jun 2026" });
    const otherButton = within(other).getByRole("button", {
      name: "Show the zone of the source of 18 Jun 2026 on the map",
    });
    expect(otherButton).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(otherButton);
    expect(onShow).toHaveBeenCalledOnce();
  });
});
