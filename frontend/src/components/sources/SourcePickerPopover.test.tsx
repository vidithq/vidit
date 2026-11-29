import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const listSourcesMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  listSources: listSourcesMock,
}));

import { BOB, OWNER, standaloneSourceItem } from "@/test/eventDetail";
import { SourcePickerPopover } from "./SourcePickerPopover";

describe("SourcePickerPopover", () => {
  beforeEach(() => {
    listSourcesMock.mockReset();
  });

  it("browses own sources on open, searches public sources on input, and filters attached ids", async () => {
    const mine = standaloneSourceItem({ id: "s1", title: "Drone feed", owner: OWNER });
    const already = standaloneSourceItem({ id: "s2", title: "Already attached", owner: OWNER });
    const other = standaloneSourceItem({ id: "s3", title: "Public clip", owner: BOB });

    listSourcesMock
      .mockResolvedValueOnce({ items: [mine, already], total: 2 })
      .mockResolvedValueOnce({ items: [other], total: 1 });

    const onSelect = vi.fn();
    render(<SourcePickerPopover attachedIds={["s2"]} onSelect={onSelect} />);

    fireEvent.click(screen.getByRole("button", { name: "Attach existing" }));

    expect(await screen.findByRole("option", { name: /Drone feed/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Already attached/ })).toBeNull();
    expect(listSourcesMock).toHaveBeenCalledWith(
      { scope: "mine", limit: 12 },
      expect.any(AbortSignal),
    );

    const combobox = screen.getByRole("combobox", { name: "Find a source" });
    fireEvent.change(combobox, { target: { value: "Public" } });

    await waitFor(() =>
      expect(listSourcesMock).toHaveBeenLastCalledWith(
        { q: "Public", scope: "public", limit: 12 },
        expect.any(AbortSignal),
      ),
    );
    fireEvent.click(await screen.findByRole("option", { name: /Public clip/ }));

    expect(onSelect).toHaveBeenCalledWith(other);
    expect(screen.queryByRole("dialog", { name: "Attach existing source" })).toBeNull();
  });

  it("stays open after pick when keepOpen is true", async () => {
    const mine = standaloneSourceItem({ id: "s1", title: "First clip", owner: OWNER });
    listSourcesMock.mockResolvedValue({ items: [mine], total: 1 });
    const onSelect = vi.fn();

    render(<SourcePickerPopover label="Add source" action="add" keepOpen onSelect={onSelect} />);
    fireEvent.click(screen.getByRole("button", { name: "Add source" }));
    fireEvent.click(await screen.findByRole("option", { name: /First clip/ }));

    expect(onSelect).toHaveBeenCalledWith(mine);
    expect(screen.getByRole("dialog", { name: "Attach existing source" })).toBeInTheDocument();
  });
});
