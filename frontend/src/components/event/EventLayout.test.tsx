import { useEffect } from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RECORD_SECTIONS } from "@/components/records/SectionHeader";
import { FORM_INVALID_LABEL } from "@/components/ui/form-styles";

import { EventLayout, type EventTourTarget } from "./EventLayout";

const slots = {
  sources: <div>sources row</div>,
  proof: { content: <div>proof card</div> },
  details: { content: <div>details card</div> },
};

const heading = (name: string) => screen.getByRole("heading", { name: new RegExp(`^${name}`) });

function MountSpy({ onMount }: { onMount: () => void }) {
  useEffect(() => {
    onMount();
  }, [onMount]);
  return <div>mounted child</div>;
}

describe("EventLayout", () => {
  it("heads each section with its eyebrow from the one table", () => {
    render(<EventLayout {...slots} location={{ content: <div>map</div> }} />);
    for (const name of ["proof", "location", "details"] as const) {
      expect(heading(RECORD_SECTIONS[name].title)).toBeInTheDocument();
    }
  });

  it("turns a flagged section's eyebrow red", () => {
    render(<EventLayout {...slots} details={{ ...slots.details, invalid: true }} />);
    expect(heading("Details")).toHaveClass(FORM_INVALID_LABEL);
    expect(heading("Proof")).not.toHaveClass(FORM_INVALID_LABEL);
  });

  it("sets an aside beside the eyebrow, out of the heading's name", () => {
    render(<EventLayout {...slots} proof={{ ...slots.proof, aside: <a href="/guide">Guide</a> }} />);
    expect(screen.getByRole("link", { name: "Guide" })).toBeInTheDocument();
    expect(heading("Proof").textContent).toBe("Proof");
  });

  it("keeps section children mounted when activeTourTarget toggles on and off", () => {
    const mountSpies = {
      sources: vi.fn(),
      proof: vi.fn(),
      location: vi.fn(),
      details: vi.fn(),
    };

    const renderWithTarget = (activeTourTarget: EventTourTarget | null) => (
      <EventLayout
        sources={<MountSpy onMount={mountSpies.sources} />}
        proof={{ content: <MountSpy onMount={mountSpies.proof} /> }}
        location={{ content: <MountSpy onMount={mountSpies.location} /> }}
        details={{ content: <MountSpy onMount={mountSpies.details} /> }}
        activeTourTarget={activeTourTarget}
      />
    );

    const { rerender } = render(renderWithTarget(null));
    for (const target of ["sources", "location", "details", "proof", null] as const) {
      rerender(renderWithTarget(target));
    }

    expect(mountSpies.sources).toHaveBeenCalledTimes(1);
    expect(mountSpies.proof).toHaveBeenCalledTimes(1);
    expect(mountSpies.location).toHaveBeenCalledTimes(1);
    expect(mountSpies.details).toHaveBeenCalledTimes(1);
  });
});
