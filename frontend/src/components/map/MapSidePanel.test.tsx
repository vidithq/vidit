import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { eventPanelContent } from "@/components/event/EventDetailBody";
import { eventDetail, source } from "@/test/eventDetail";
import { MapSidePanel } from "./MapSidePanel";

describe("MapSidePanel", () => {
  it("renders a clickable panel with a neutral heading, isolated source hover, and z-20 children", () => {
    const geo = {
      ...eventDetail("e1", "Strike on rail yard"),
      origin: "x_bot" as const,
      origin_url: "https://x.com/analyst/status/42",
      requested_by: null,
      proof: '<p>Matched via <a href="https://example.org/sat">satellite</a>.</p>',
      sources: [
        source({
          id: "s1",
          title: "Drone clip",
          links: [
            {
              url: "https://t.me/channel/1",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
        }),
      ],
    };

    const { container } = render(
      <MapSidePanel
        resource={{ data: geo, error: null, loading: false, refetch: vi.fn() }}
        onClose={vi.fn()}
        content={eventPanelContent}
      />,
    );

    const frame = container.firstElementChild as HTMLElement;
    expect(frame).toHaveClass("group/panel", "transition-colors");
    expect(frame.className).toContain(
      "[&:not(:has([data-panel-nested]:hover))]:hover:border-orange-500/40",
    );

    const heading = screen.getByRole("heading", { level: 2, name: "Strike on rail yard" });
    expect(heading).toHaveClass("text-neutral-100");
    expect(heading).not.toHaveClass("text-orange-400");
    expect(within(heading).queryByRole("link")).toBeNull();

    const coverLink = screen.getByRole("link", { name: "Strike on rail yard" });
    expect(coverLink).toHaveAttribute("href", "/events/e1");
    expect(coverLink).toHaveClass("absolute", "inset-0", "z-10");

    const closeButton = screen.getByRole("button", { name: "Close detail panel" });
    expect(closeButton).toHaveClass("z-20");

    const authorLink = screen.getByRole("link", { name: "ana" });
    expect(authorLink.closest(".z-20")).not.toBeNull();

    const sourceBlock = screen.getByRole("region", { name: "Source 1" });
    expect(sourceBlock.parentElement?.closest(".z-20")).not.toBeNull();
    expect(sourceBlock.closest("[data-panel-nested]")).not.toBeNull();

    expect(screen.getByText("Bot")).toHaveTextContent("X Bot");
    expect(screen.queryByRole("link", { name: /X Bot/i })).toBeNull();

    const proofLink = screen.getByRole("link", { name: "satellite" });
    expect(proofLink.closest(".z-20")).not.toBeNull();
  });

  it("does not apply tappable hover while loading", () => {
    const { container } = render(
      <MapSidePanel
        resource={{ data: null, error: null, loading: true, refetch: vi.fn() }}
        onClose={vi.fn()}
        content={eventPanelContent}
      />,
    );

    const frame = container.firstElementChild as HTMLElement;
    expect(frame.className).not.toContain("hover:border-orange-500/40");
    expect(screen.getByRole("button", { name: "Close detail panel" })).toHaveClass("z-20");
  });
});
