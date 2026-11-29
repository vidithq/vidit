import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PREVIEW_INTENT_MS } from "./MapPreviewCard";
import { useMapHoverIntent } from "./useMapHoverIntent";

describe("useMapHoverIntent", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("reveals the target and fires onIntent only after the hover delay", () => {
    const onTargetChange = vi.fn();
    const onIntent = vi.fn();
    const { result } = renderHook(() =>
      useMapHoverIntent<{ id: string }>({ onTargetChange, onIntent }),
    );

    act(() => result.current.setHover({ id: "e1" }));
    expect(result.current.hover).toBeNull();
    expect(onTargetChange).toHaveBeenCalledWith({ id: "e1" });
    expect(onIntent).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(result.current.hover).toEqual({ id: "e1" });
    expect(onIntent).toHaveBeenCalledWith({ id: "e1" });
  });

  it("cancels a pending timer when cleared or unmounted", () => {
    const onIntent = vi.fn();
    const { result, unmount } = renderHook(() =>
      useMapHoverIntent<{ id: string }>({ onIntent }),
    );

    act(() => result.current.setHover({ id: "e1" }));
    act(() => result.current.setHover(null));
    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(result.current.hover).toBeNull();
    expect(onIntent).not.toHaveBeenCalled();

    act(() => result.current.setHover({ id: "e2" }));
    unmount();
    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(onIntent).not.toHaveBeenCalled();
  });

  it("suppresses hover intent when disabled", () => {
    const onTargetChange = vi.fn();
    const onIntent = vi.fn();
    const { result } = renderHook(() =>
      useMapHoverIntent<{ id: string }>({ enabled: false, onTargetChange, onIntent }),
    );

    act(() => result.current.setHover({ id: "e1" }));
    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(result.current.hover).toBeNull();
    expect(onTargetChange).toHaveBeenCalledWith(null);
    expect(onIntent).not.toHaveBeenCalled();
  });

  it("clears the active preview and cancels a pending timer when resetKey changes", () => {
    const onIntent = vi.fn();
    const { result, rerender } = renderHook(
      ({ resetKey }) => useMapHoverIntent<{ id: string }>({ resetKey, onIntent }),
      { initialProps: { resetKey: "a" } },
    );

    act(() => result.current.setHover({ id: "e1" }));
    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(result.current.hover).toEqual({ id: "e1" });

    rerender({ resetKey: "b" });
    expect(result.current.hover).toBeNull();

    act(() => result.current.setHover({ id: "e2" }));
    rerender({ resetKey: "c" });
    act(() => {
      vi.advanceTimersByTime(PREVIEW_INTENT_MS);
    });
    expect(result.current.hover).toBeNull();
    expect(onIntent).toHaveBeenCalledTimes(1);
  });
});
