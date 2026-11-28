import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

const addEventToCase = vi.fn();
const removeEventFromCase = vi.fn();
vi.mock("@/lib/cases", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cases")>()),
  addEventToCase: (c: string, e: string) => addEventToCase(c, e),
  removeEventFromCase: (c: string, e: string) =>
    removeEventFromCase(c, e),
}));

import type { CaseMembership } from "@/lib/cases";

import { AddToCasePanel } from "./AddToCasePanel";

const MEMBERSHIPS: CaseMembership[] = [
  {
    id: "c1",
    title: "Kupiansk rail corridor",
    cover: [],
    event_count: 1,
    in_case: false,
  },
  {
    id: "c2",
    title: "Zaporizhzhia plant perimeter",
    cover: [{ url: "https://media.example.com/plant.jpg", kind: "image", role: "proof" }],
    event_count: 12,
    in_case: true,
  },
];

/** The row for one case (the switch and its state). */
function row(title: string): HTMLElement {
  return screen.getByRole("switch", { name: title });
}

beforeEach(() => {
  useApiResource.mockReturnValue({ data: MEMBERSHIPS, error: null });
});

describe("AddToCasePanel", () => {
  it("reads the owner's cases with this event's state on each", () => {
    render(<AddToCasePanel eventId="e1" />);

    expect(useApiResource).toHaveBeenCalledWith("/events/e1/cases");
    expect(row("Kupiansk rail corridor")).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(row("Zaporizhzhia plant perimeter")).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  it("gives each row the reading-size shape, with what the case holds", () => {
    render(<AddToCasePanel eventId="e1" />);

    // A described `<ToggleRow>` sets the title at reading size; the count is its line.
    expect(screen.getByText("1 event")).toBeInTheDocument();
    expect(screen.getByText("12 events")).toBeInTheDocument();
    expect(row("Kupiansk rail corridor")).toBeInTheDocument();
  });

  it("flips the row on the click and writes behind it", async () => {
    addEventToCase.mockResolvedValue(undefined);

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Kupiansk rail corridor"));

    expect(row("Kupiansk rail corridor")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await waitFor(() =>
      expect(addEventToCase).toHaveBeenCalledWith("c1", "e1"),
    );
    expect(row("Kupiansk rail corridor")).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  it("takes the event off a case it is already on", async () => {
    removeEventFromCase.mockResolvedValue(undefined);

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Zaporizhzhia plant perimeter"));

    await waitFor(() =>
      expect(removeEventFromCase).toHaveBeenCalledWith("c2", "e1"),
    );
    expect(row("Zaporizhzhia plant perimeter")).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  it("counts the event onto the case as the row flips", async () => {
    addEventToCase.mockResolvedValue(undefined);

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Kupiansk rail corridor"));

    expect(screen.getByText("2 events")).toBeInTheDocument();
    await waitFor(() =>
      expect(addEventToCase).toHaveBeenCalledWith("c1", "e1"),
    );
    expect(screen.getByText("2 events")).toBeInTheDocument();
  });

  it("counts the event off a case it leaves", async () => {
    removeEventFromCase.mockResolvedValue(undefined);

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Zaporizhzhia plant perimeter"));

    await waitFor(() =>
      expect(removeEventFromCase).toHaveBeenCalledWith("c2", "e1"),
    );
    expect(screen.getByText("11 events")).toBeInTheDocument();
  });

  it("rolls the count back with the bit", async () => {
    addEventToCase.mockRejectedValue(new Error("Nope."));

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Kupiansk rail corridor"));

    await waitFor(() => expect(screen.getByText("Nope.")).toBeInTheDocument());
    expect(row("Kupiansk rail corridor")).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(screen.getByText("1 event")).toBeInTheDocument();
  });

  it("puts the bit back and says why when the write is refused", async () => {
    addEventToCase.mockRejectedValue(
      new Error("This geolocation cannot be shelved."),
    );

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Kupiansk rail corridor"));

    await waitFor(() =>
      expect(
        screen.getByText("This geolocation cannot be shelved."),
      ).toBeInTheDocument(),
    );
    expect(row("Kupiansk rail corridor")).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  it("rolls a removal back to on when it is refused", async () => {
    removeEventFromCase.mockRejectedValue(new Error("Nope."));

    render(<AddToCasePanel eventId="e1" />);
    fireEvent.click(row("Zaporizhzhia plant perimeter"));

    await waitFor(() => expect(screen.getByText("Nope.")).toBeInTheDocument());
    expect(row("Zaporizhzhia plant perimeter")).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  it("sends a new case to the create page, carrying this event", () => {
    render(<AddToCasePanel eventId="e1" />);

    // The create page carries this event and comes back, so the panel writes no
    // form of its own.
    const link = screen.getByRole("link", { name: "New case" });
    expect(link).toHaveAttribute("href", "/cases/new?event=e1");
    expect(link.querySelectorAll("svg")).toHaveLength(1);
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
  });

  it("offers to open the first one when the analyst holds none", () => {
    useApiResource.mockReturnValue({ data: [], error: null });

    render(<AddToCasePanel eventId="e1" />);

    expect(screen.getByText("No cases yet.")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "New case" }),
    ).toHaveAttribute("href", "/cases/new?event=e1");
  });

  it("leads each row with the case's cover, as the bulk add does", () => {
    const { container } = render(<AddToCasePanel eventId="e1" />);

    expect(container.querySelector('img[src*="plant.jpg"]')).not.toBeNull();
    expect(container.querySelector(".lucide-layers")).not.toBeNull();
    expect(screen.queryByText("no media")).toBeNull();
  });

  it("finds a case by title and adds the event to it", async () => {
    const titles = ["Avdiivka", "Bakhmut", "Chasiv Yar", "Dam breach", "Kupiansk", "Pokrovsk"];
    useApiResource.mockReturnValue({
      data: titles.map((title, i) => ({
        id: `c${i}`,
        title,
        cover: [],
        event_count: i,
        in_case: false,
      })),
      error: null,
    });
    render(<AddToCasePanel eventId="e1" />);

    fireEvent.change(screen.getByRole("combobox", { name: "Find a case" }), {
      target: { value: "ba" },
    });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      expect.stringMatching(/^Bakhmut/),
    ]);
    fireEvent.click(screen.getByRole("option", { name: /^Bakhmut/ }));

    expect(await screen.findByRole("switch", { name: "Bakhmut" })).toBeChecked();
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("says so when the read itself fails", () => {
    useApiResource.mockReturnValue({ data: null, error: "Request failed" });

    render(<AddToCasePanel eventId="e1" />);

    expect(screen.getByText("Request failed")).toBeInTheDocument();
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  });
});
