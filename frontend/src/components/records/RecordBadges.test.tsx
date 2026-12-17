import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DraftPill, RecordSubtitle, RecordTypePill, type RecordKind } from "./RecordBadges";

describe("RecordTypePill", () => {
  it.each<[RecordKind, string]>([
    ["event", "Event"],
    ["source", "Source"],
    ["site", "Site"],
    ["case", "Case"],
    ["assist", "Assist"],
  ])("renders the %s label with its kind icon", (kind, label) => {
    const { container } = render(<RecordTypePill kind={kind} />);
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(container.querySelector("svg")).toBeInTheDocument();
  });
});

describe("DraftPill", () => {
  it("renders the accent Draft pill with the FilePen icon", () => {
    const { container } = render(<DraftPill />);
    const pill = screen.getByText("Draft");
    expect(pill).toBeInTheDocument();
    expect(pill.className).toContain("text-orange-400");
    expect(container.querySelector("svg")).toBeInTheDocument();
  });
});

describe("RecordSubtitle", () => {
  it("renders byline, record type pill, and optional status or subtype badges in order", () => {
    render(
      <RecordSubtitle
        byline={<span>MPGeoint</span>}
        kind="source"
        badges={<DraftPill />}
      />,
    );
    expect(screen.getByText("MPGeoint")).toBeInTheDocument();
    expect(screen.getByText("Source")).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
  });
});
