import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { textHtml } from "@/test/richTextEditorStub";

vi.mock("@/components/editor/RichTextEditor", () => import("@/test/richTextEditorStub"));

vi.mock("next/navigation", () => import("@/test/navigationStub"));

// MapLibre needs WebGL; the stub reports the pins it was handed.
vi.mock("@/components/map/Map", () => ({
  default: ({ points }: { points: unknown[] }) => (
    <div data-testid="map" data-points={points.length} />
  ),
}));

// The picker is `EventPicker.test.tsx`'s subject.
vi.mock("@/hooks/useCursorList", () => ({
  useCursorList: () => ({
    items: [],
    error: null,
    loading: false,
    loadingMore: false,
    hasMore: false,
    loadMore: vi.fn(),
    reload: vi.fn(),
  }),
}));

import { CASE_DESCRIPTION_MAX_LEN } from "@/lib/cases";

import { CaseDetailsForm } from "./CaseDetailsForm";

const onSubmit = vi.fn();
const onCancel = vi.fn();

/**
 * Render, then wait for the `next/dynamic` editor (one microtask after first
 *  *  paint).
 */
async function renderForm(props: Record<string, unknown> = {}) {
  const result = render(
    <CaseDetailsForm
      title="New case"
      owner={{ username: "ana", avatar_url: null }}
      backFallback="/profile/ana"
      username="ana"
      submitLabel="Create case"
      submitAction="newCase"
      onSubmit={onSubmit}
      onCancel={onCancel}
      {...props}
    />,
  );
  await screen.findByRole("textbox", { name: "Description" });
  return result;
}

const titleField = () => screen.getByLabelText("Title");
const descriptionField = () =>
  screen.getByRole("textbox", { name: "Description" });
const submit = () => screen.getByRole("button", { name: "Create case" });

function fill(title: string, description: string) {
  fireEvent.change(titleField(), { target: { value: title } });
  fireEvent.change(descriptionField(), { target: { value: description } });
}

describe("CaseDetailsForm", () => {
  it("writes the description in the rich-text editor, without images", async () => {
    await renderForm();

    expect(descriptionField()).toHaveAttribute("data-allow-images", "false");
  });

  it("hands back the HTML the editor emitted", async () => {
    await renderForm();
    fill("March strikes", "Strikes on the corridor through March.");
    fireEvent.click(submit());

    expect(onSubmit).toHaveBeenCalledWith(
      "March strikes",
      textHtml("Strikes on the corridor through March."),
      [],
      [],
    );
  });

  it("counts the description's text, so marking a word up costs nothing", async () => {
    await renderForm();
    fill("March strikes", "Twelve chars");

    // Counted over the plain-text projection, as the server measures the cap.
    expect(
      screen.getByText(`12 / ${CASE_DESCRIPTION_MAX_LEN}`),
    ).toBeInTheDocument();
  });

  it("counts what the submit still refuses, and flags it red on click", async () => {
    await renderForm();

    // Never disabled: the badge names the gaps before the click.
    expect(submit()).not.toBeDisabled();
    expect(
      screen.getByRole("button", { name: "2 missing: Title, Description" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(submit());

    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText(/^Fill in the required fields/)).toHaveTextContent(
      "Fill in the required fields before continuing: Title, Description.",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(titleField()).toBeInvalid();
    expect(descriptionField()).toHaveAttribute("data-invalid", "true");

    // Filling a field clears its flag and its line.
    fireEvent.change(titleField(), { target: { value: "March strikes" } });
    expect(titleField()).not.toBeInvalid();
    expect(screen.getByText(/^Fill in the required fields/)).not.toHaveTextContent("Title");
  });

  it("refuses a title alone: the description is required on its own", async () => {
    await renderForm();
    fireEvent.change(titleField(), { target: { value: "March strikes" } });

    expect(
      screen.getByRole("button", { name: "1 missing: Description" }),
    ).toBeInTheDocument();
    fireEvent.click(submit());

    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText(/^Fill in the required fields/)).toHaveTextContent(
      "Fill in the required fields before continuing: Description.",
    );
    expect(descriptionField()).toHaveAttribute("data-invalid", "true");
    expect(titleField()).not.toBeInvalid();
  });

  it("refuses a description whose text is blank", async () => {
    await renderForm();
    fill("March strikes", "   ");
    fireEvent.click(submit());

    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText(/^Fill in the required fields/)).toHaveTextContent("Description");

    fireEvent.change(descriptionField(), { target: { value: "Something." } });
    expect(screen.queryByText(/^Fill in the required fields/)).toBeNull();
    fireEvent.click(submit());
    expect(onSubmit).toHaveBeenCalled();
  });

  it("refuses a description past the cap, and flags the editor red as it is typed", async () => {
    await renderForm();
    fill("March strikes", "x".repeat(CASE_DESCRIPTION_MAX_LEN + 1));

    // The outline and the counter turn over together, before any click.
    expect(descriptionField()).toHaveAttribute("data-invalid", "true");
    expect(
      screen.getByRole("button", {
        name: `1 missing: Description (${CASE_DESCRIPTION_MAX_LEN} characters at most)`,
      }),
    ).toBeInTheDocument();
    fireEvent.click(submit());
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("puts Cancel beside the submit in the page's actions", async () => {
    await renderForm();

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(actions).toContainElement(submit());
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Drop this case" })).toBeNull();
  });

  it("renders a confirming delete button in Actions when onDelete is set", async () => {
    const onDelete = vi.fn();
    await renderForm({ onDelete, deleteLabel: "Drop this case" });

    const actions = screen.getByRole("complementary", { name: "Actions" });
    const drop = screen.getByRole("button", { name: "Drop this case" });
    expect(actions).toContainElement(drop);
    fireEvent.click(drop);
    expect(onDelete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirm drop this case" }));
    expect(onDelete).toHaveBeenCalledOnce();
  });

  it("disarms the delete confirm on Escape, from the page and from the focused button", async () => {
    const onDelete = vi.fn();
    await renderForm({ onDelete, deleteLabel: "Drop this case" });

    fireEvent.click(screen.getByRole("button", { name: "Drop this case" }));
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.getByRole("button", { name: "Drop this case" })).toBeInTheDocument();

    const drop = screen.getByRole("button", { name: "Drop this case" });
    fireEvent.click(drop);
    drop.focus();
    fireEvent.keyDown(drop, { key: "Escape" });
    expect(screen.getByRole("button", { name: "Drop this case" })).toBeInTheDocument();
    expect(onDelete).not.toHaveBeenCalled();
  });

  it("opens an edit on the case's own description", async () => {
    await renderForm({
      initialTitle: "Kupiansk rail corridor",
      initialDescription: textHtml("Three days of strikes."),
      submitLabel: "Save case",
    });

    expect(titleField()).toHaveValue("Kupiansk rail corridor");
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));
    expect(onSubmit).toHaveBeenCalledWith(
      "Kupiansk rail corridor",
      textHtml("Three days of strikes."),
      [],
      [],
    );
  });

  it("lays out like the case page: the byline, then Coverage and Details", async () => {
    await renderForm();

    expect(screen.getByRole("link", { name: "ana" })).toHaveAttribute("href", "/profile/ana");
    expect(screen.getByText("Case")).toBeInTheDocument();
    expect(screen.getByText("The map shows the events you add.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Details" })).toBeInTheDocument();
  });

  it("maps the held events and adds them up in Details", async () => {
    const held = (id: string, date: string, coords: { lat: number; lng: number } | null) => ({
      id,
      title: `Strike ${id}`,
      status: "geolocated" as const,
      media: null,
      is_graphic: false,
      occurred_date: date,
      coords,
      tags: [],
    });
    await renderForm({
      initialEvents: [
        held("e1", "2026-03-14", { lat: 49.71, lng: 37.616 }),
        held("e2", "2026-03-16", null),
      ],
    });

    expect(await screen.findByTestId("map")).toHaveAttribute("data-points", "1");
    expect(screen.getByText("14 Mar 2026 to 16 Mar 2026")).toBeInTheDocument();
  });

  it("deduplicates overlapping manual picks and matched search rows in Details and on the map", async () => {
    const held = (id: string, date: string) => ({
      id,
      title: `Strike ${id}`,
      status: "geolocated" as const,
      media: null,
      is_graphic: false,
      occurred_date: date,
      coords: { lat: 49.71, lng: 37.616 },
      tags: [],
    });
    await renderForm({
      initialEvents: [held("e1", "2026-03-14")],
      matched: {
        rows: [held("e1", "2026-03-14"), held("e2", "2026-03-16")],
        total: 4,
        walk: { hasMore: false, loadingMore: false, loadMore: vi.fn(), error: null, loading: false },
        onRemove: vi.fn(),
      },
    });

    expect(await screen.findByTestId("map")).toHaveAttribute("data-points", "2");
    expect(screen.getAllByText("4 events")).toHaveLength(1);
  });

  it("seeds initialSources and submits remaining sourceIds after removal", async () => {
    await renderForm({
      initialTitle: "Kupiansk rail corridor",
      initialDescription: textHtml("Three days of strikes."),
      initialSources: [
        {
          id: "s1",
          title: "Depot drone",
          links: [],
          capture_device: "drone",
          media: null,
          is_graphic: false,
        },
        {
          id: "s2",
          title: "Bridge dashcam",
          links: [],
          capture_device: "dashcam",
          media: null,
          is_graphic: false,
        },
      ],
      submitLabel: "Save case",
    });

    expect(screen.getByRole("heading", { name: "Sources (2)" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove Depot drone" }));
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));

    expect(onSubmit).toHaveBeenCalledWith(
      "Kupiansk rail corridor",
      textHtml("Three days of strikes."),
      [],
      ["s2"],
    );
  });
});
