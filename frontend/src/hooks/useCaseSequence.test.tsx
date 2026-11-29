import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchCaseSequence = vi.fn();
vi.mock("@/lib/cases", () => ({
  fetchCaseSequence: (id: string, signal?: AbortSignal) =>
    fetchCaseSequence(id, signal),
}));

import type { EventListItem } from "@/types";

import { useCaseSequence } from "./useCaseSequence";

const ITEMS = [{ id: "e1" }, { id: "e2" }] as unknown as EventListItem[];

beforeEach(() => {
  fetchCaseSequence.mockResolvedValue(ITEMS);
});

describe("useCaseSequence", () => {
  it("hands the walk over once it lands", async () => {
    const { result } = renderHook(() => useCaseSequence("c1"));

    expect(result.current.loading).toBe(true);
    expect(result.current.items).toBeNull();

    await waitFor(() => expect(result.current.items).toEqual(ITEMS));
    expect(fetchCaseSequence).toHaveBeenCalledWith(
      "c1",
      expect.any(AbortSignal),
    );
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it("reads nothing without an id, and resets when id becomes empty", async () => {
    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useCaseSequence(id),
      { initialProps: { id: "" } },
    );

    expect(fetchCaseSequence).not.toHaveBeenCalled();
    expect(result.current.items).toBeNull();
    expect(result.current.loading).toBe(true);

    rerender({ id: "c1" });
    await waitFor(() => expect(result.current.items).toEqual(ITEMS));

    rerender({ id: "" });
    expect(result.current.items).toBeNull();
    expect(result.current.error).toBeNull();
  });

  it("says what went wrong rather than waiting forever and supports refetch", async () => {
    fetchCaseSequence.mockRejectedValueOnce(new Error("Gone."));

    const { result } = renderHook(() => useCaseSequence("c1"));

    await waitFor(() => expect(result.current.error?.message).toBe("Gone."));
    expect(result.current.loading).toBe(false);
    expect(result.current.items).toBeNull();

    fetchCaseSequence.mockResolvedValueOnce(ITEMS);
    act(() => result.current.refetch());
    await waitFor(() => expect(result.current.items).toEqual(ITEMS));
  });

  it("shows nothing of the case just left while the next one reads", async () => {
    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useCaseSequence(id),
      { initialProps: { id: "c1" } },
    );

    await waitFor(() => expect(result.current.items).toEqual(ITEMS));

    let land: (items: EventListItem[]) => void = () => {};
    fetchCaseSequence.mockReturnValue(
      new Promise<EventListItem[]>((resolve) => {
        land = resolve;
      }),
    );
    rerender({ id: "c2" });

    expect(result.current.items).toBeNull();
    expect(result.current.loading).toBe(true);

    const NEXT = [{ id: "e3" }] as unknown as EventListItem[];
    land(NEXT);
    await waitFor(() => expect(result.current.items).toEqual(NEXT));
  });

  it("clears the error of the case just left", async () => {
    fetchCaseSequence.mockRejectedValue(new Error("Gone."));
    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useCaseSequence(id),
      { initialProps: { id: "c1" } },
    );

    await waitFor(() => expect(result.current.error?.message).toBe("Gone."));

    fetchCaseSequence.mockResolvedValue(ITEMS);
    rerender({ id: "c2" });

    expect(result.current.error).toBeNull();
    await waitFor(() => expect(result.current.items).toEqual(ITEMS));
  });

  it("drops a walk that lands after the id moved on", async () => {
    let land: (items: EventListItem[]) => void = () => {};
    fetchCaseSequence.mockReturnValueOnce(
      new Promise<EventListItem[]>((resolve) => {
        land = resolve;
      }),
    );
    const NEXT = [{ id: "e3" }] as unknown as EventListItem[];
    fetchCaseSequence.mockResolvedValue(NEXT);

    const { result, rerender } = renderHook(
      ({ id }: { id: string }) => useCaseSequence(id),
      { initialProps: { id: "c1" } },
    );
    rerender({ id: "c2" });

    // The first walk answers after the reader opened another case.
    land(ITEMS);
    await waitFor(() => expect(result.current.items).toEqual(NEXT));
    expect(result.current.items).not.toEqual(ITEMS);
  });

  it("aborts the walk it leaves behind", async () => {
    const { unmount } = renderHook(() => useCaseSequence("c1"));

    const signal = fetchCaseSequence.mock.calls[0][1] as AbortSignal;
    expect(signal.aborted).toBe(false);
    unmount();

    expect(signal.aborted).toBe(true);
  });
});
