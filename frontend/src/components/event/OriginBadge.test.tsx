import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OriginBadge, OriginInline } from "./OriginBadge";

describe("OriginBadge", () => {
  it("renders nothing for manual or null origin", () => {
    const { container, rerender } = render(<OriginBadge origin="manual" />);
    expect(container.firstChild).toBeNull();
    rerender(<OriginBadge origin={null} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders a non-clickable neutral pill for x_bot without X doubling", () => {
    render(<OriginBadge origin="x_bot" />);
    const pill = screen.getByText("Bot");
    expect(pill).toHaveTextContent("X Bot");
    expect(pill.querySelector(".sr-only")).toHaveTextContent("X");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("renders a neutral pill without a link for Azimut, OSA and Assist origins", () => {
    const { rerender } = render(<OriginBadge origin="azimut" />);
    expect(screen.getByText("Azimut")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();

    rerender(<OriginBadge origin="osa" />);
    expect(screen.getByText("OSA file")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();

    rerender(<OriginBadge origin="assist" />);
    expect(screen.getByText("Assist")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });
});

describe("OriginInline", () => {
  it("renders the compact origin label with sr-only X prefix for x_archive", () => {
    render(<OriginInline origin="x_archive" />);
    const label = screen.getByText("Archive");
    expect(label).toHaveTextContent("X Archive");
    expect(label.querySelector(".sr-only")).toHaveTextContent("X");
  });
});
