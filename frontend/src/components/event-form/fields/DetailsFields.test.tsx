import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { EventTimeDraft, ProofPointDraft } from "@/lib/osaFields";
import { DetailsFields } from "./DetailsFields";

const baseProps = {
  eventDate: "",
  setEventDate: () => {},
  eventTime: "",
  setEventTime: () => {},
  taxonomy: {
    conflicts: [],
    suggestedConflicts: [],
    blockedMessage: null,
    tags: [],
    setTags: () => {},
    suggestedTags: [],
    reloadConflicts: () => {},
    conflictsError: null,
  },
  selectedTagIds: [],
  setSelectedTagIds: () => {},
  selectedConflictIds: [],
  setSelectedConflictIds: () => {},
};

describe("DetailsFields", () => {
  it("renders the two dates and their ? help", () => {
    render(<DetailsFields {...baseProps} />);
    expect(screen.getByText("Event date")).toBeInTheDocument();
    expect(screen.getByText("Event time")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "What is the event date?" })).toBeInTheDocument();
  });

  it("carries no optional marker on the event date and event time", () => {
    render(<DetailsFields {...baseProps} />);
    for (const field of ["Event date", "Event time"]) {
      expect(screen.getByText(field).closest("label")).not.toHaveTextContent("optional");
    }
  });

  it("reports a typed date", () => {
    const setEventDate = vi.fn();
    render(<DetailsFields {...baseProps} setEventDate={setEventDate} />);
    fireEvent.change(document.getElementById("occurred_date")!, {
      target: { value: "2026-03-14" },
    });
    expect(setEventDate).toHaveBeenCalledWith("2026-03-14");
  });

  it("turns the provenance URL into a link, without an editable field", () => {
    render(<DetailsFields {...baseProps} detectedFromUrl="https://x.com/analyst/status/1" />);
    const link = screen.getByRole("link", { name: "https://x.com/analyst/status/1" });
    expect(link).toHaveAttribute("href", "https://x.com/analyst/status/1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByDisplayValue("https://x.com/analyst/status/1")).toBeNull();
    expect(screen.getByText(/provenance, can't change/)).toBeInTheDocument();
    expect(screen.getByText("Detected from")).toBeInTheDocument();
  });

  it("labels a bot-opened request's provenance as where it was requested from", () => {
    render(
      <DetailsFields {...baseProps} detectedFromUrl="https://x.com/a/status/1" openedAsRequest />
    );
    expect(screen.getByText("Requested from")).toBeInTheDocument();
  });

  it("renders no provenance field when there is no provenance URL", () => {
    render(<DetailsFields {...baseProps} />);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("collapses OSA metadata when empty and edits topics, license, dates, and proof points", () => {
    function Host() {
      const [extraTimes, setExtraTimes] = useState<EventTimeDraft[]>([]);
      const [proofPoints, setProofPoints] = useState<ProofPointDraft[]>([]);
      const [topics, setTopics] = useState<string[]>([]);
      const [license, setLicense] = useState("");
      return (
        <DetailsFields
          {...baseProps}
          extraTimes={extraTimes}
          setExtraTimes={setExtraTimes}
          proofPoints={proofPoints}
          setProofPoints={setProofPoints}
          topics={topics}
          setTopics={setTopics}
          license={license}
          setLicense={setLicense}
          sourceCount={1}
        />
      );
    }

    render(<Host />);
    const toggle = screen.getByRole("button", { name: "OSA metadata" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    // Invalid QID shows an error; valid QID adds a removable pill.
    const topicInput = screen.getByLabelText("Wikidata topics");
    fireEvent.change(topicInput, { target: { value: "not-a-qid" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Q110999040");

    fireEvent.change(topicInput, { target: { value: "q42" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(screen.getByText("Q42")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("License"), { target: { value: "CC-BY-4.0" } });
    expect(screen.getByLabelText("License")).toHaveValue("CC-BY-4.0");

    fireEvent.click(screen.getByRole("button", { name: "Add date" }));
    expect(screen.getByLabelText("Additional date 1 value")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add proof point" }));
    expect(screen.getByLabelText("Proof point 1 latitude")).toBeInTheDocument();
  });
});
