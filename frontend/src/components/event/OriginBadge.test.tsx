import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OriginBadge, OriginInline } from "./OriginBadge";

describe("OriginBadge", () => {
  it("renders nothing for manual origin without a URL", () => {
    const { container } = render(<OriginBadge origin="manual" url={null} />);
    expect(container.firstChild).toBeNull();
  });

  it("links directly to origin_url with the origin label when set", () => {
    render(<OriginBadge origin="x_bot" url="https://x.com/analyst/status/123" />);
    const link = screen.getByRole("link", { name: "X bot" });
    expect(link).toHaveAttribute("href", "https://x.com/analyst/status/123");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("renders a neutral pill without a link for Azimut and OSA imports without a URL", () => {
    const { rerender } = render(<OriginBadge origin="azimut" url={null} />);
    expect(screen.getByText("Azimut")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();

    rerender(<OriginBadge origin="osa" url={null} />);
    expect(screen.getByText("OSA file")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("falls back to the hostname when manual origin carries a URL", () => {
    render(<OriginBadge origin="manual" url="https://x.com/analyst/status/456" />);
    const link = screen.getByRole("link", { name: "x.com" });
    expect(link).toHaveAttribute("href", "https://x.com/analyst/status/456");
  });
});

describe("OriginInline", () => {
  it("renders the compact origin label for non-manual origins", () => {
    render(<OriginInline origin="x_archive" />);
    expect(screen.getByText("X archive")).toBeInTheDocument();
  });
});
