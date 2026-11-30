import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OriginBadge, OriginInline } from "./OriginBadge";

describe("OriginBadge", () => {
  it("renders nothing for manual origin without a URL", () => {
    const { container } = render(<OriginBadge origin="manual" url={null} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders a non-clickable neutral pill for x_bot even when a URL is passed, without X doubling", () => {
    render(<OriginBadge origin="x_bot" url="https://x.com/analyst/status/123" />);
    const pill = screen.getByText("Bot");
    expect(pill).toHaveTextContent("X Bot");
    expect(pill.querySelector(".sr-only")).toHaveTextContent("X");
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("renders a neutral pill without a link for Azimut and OSA imports without a URL", () => {
    const { rerender } = render(<OriginBadge origin="azimut" url={null} />);
    expect(screen.getByText("Azimut")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();

    rerender(<OriginBadge origin="osa" url={null} />);
    expect(screen.getByText("OSA file")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("renders an outbound link with the hostname when manual origin carries a URL", () => {
    render(<OriginBadge origin="manual" url="https://x.com/analyst/status/456" />);
    const link = screen.getByRole("link", { name: "x.com" });
    expect(link).toHaveAttribute("href", "https://x.com/analyst/status/456");
    expect(link).toHaveAttribute("target", "_blank");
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
