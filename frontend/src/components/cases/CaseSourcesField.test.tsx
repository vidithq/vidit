import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const listSourcesMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  listSources: listSourcesMock,
}));

import { OWNER, source, standaloneSourceItem } from "@/test/eventDetail";
import { CaseSourcesField } from "./CaseSourcesField";

describe("CaseSourcesField", () => {
  it("shows empty state and adds an existing source through the picker", async () => {
    const picked = standaloneSourceItem({ id: "s2", title: "New clip", owner: OWNER });
    listSourcesMock.mockResolvedValue({ items: [picked], total: 1 });
    const onAdd = vi.fn();
    const onRemove = vi.fn();

    render(<CaseSourcesField sources={[]} onAdd={onAdd} onRemove={onRemove} />);

    expect(screen.getByRole("heading", { name: "Sources" })).toBeInTheDocument();
    expect(screen.getByText("No sources in this case yet.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add source" }));
    fireEvent.click(await screen.findByRole("option", { name: /New clip/ }));

    expect(onAdd).toHaveBeenCalledWith(picked);
  });

  it("lists held sources with count and calls onRemove", () => {
    const onRemove = vi.fn();
    render(
      <CaseSourcesField
        sources={[source({ id: "s1", title: "Bridge footage", role: null })]}
        onAdd={vi.fn()}
        onRemove={onRemove}
      />,
    );

    expect(screen.getByRole("heading", { name: "Sources (1)" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Sources in this case" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove Bridge footage" }));
    expect(onRemove).toHaveBeenCalledWith("s1");
  });
});
