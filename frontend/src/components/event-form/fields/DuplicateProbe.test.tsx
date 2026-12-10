import { act, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  DuplicateMatchesList,
  duplicateMatchesHeading,
  useDuplicateProbe,
} from "./DuplicateProbe";
import type { PossibleDuplicate } from "@/types";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

// Capture each apiFetch call with its abort signal and resolve/reject handles.
interface CapturedCall {
  path: string;
  signal: AbortSignal;
  resolve: (value: unknown) => void;
  reject: (reason: unknown) => void;
}

let calls: CapturedCall[];

beforeEach(() => {
  vi.useFakeTimers();
  calls = [];
  apiFetch.mockImplementation(
    (path: string, options?: RequestInit) =>
      new Promise((resolve, reject) => {
        calls.push({
          path,
          signal: options?.signal as AbortSignal,
          resolve,
          reject,
        });
      }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

function hit(id: string, title: string): PossibleDuplicate {
  return {
    id,
    title,
    coords: { lat: 48, lng: 37 },
    occurred_date: "2026-01-05",
    source_urls: ["https://t.me/channel/1"],
    distance_m: 120,
    owner: {
      id: "u1",
      username: "ana",
    },
  };
}

const baseProps = {
  enabled: true,
  lat: "48.0",
  lng: "37.0",
  sourceUrl: "https://t.me/channel/1",
  eventDate: "",
};

function renderProbe(overrides: Partial<typeof baseProps> = {}) {
  return renderHook((props: typeof baseProps) => useDuplicateProbe(props), {
    initialProps: { ...baseProps, ...overrides },
  });
}

describe("useDuplicateProbe", () => {
  it("never probes when disabled", () => {
    renderProbe({ enabled: false });
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(calls).toHaveLength(0);
  });

  it("never probes without valid coordinates", () => {
    renderProbe({ lat: "not-a-number" });
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(calls).toHaveLength(0);
  });

  it("rejects trailing garbage like 48.5abc via coordinatePair", () => {
    renderProbe({ lat: "48.5abc" });
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(calls).toHaveLength(0);
  });

  it("never probes when both source URL and event date are empty", () => {
    renderProbe({ sourceUrl: "", eventDate: "" });
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(calls).toHaveLength(0);
  });

  it("debounces, probes with the populated params, and returns hits silently", async () => {
    const { result } = renderProbe({ eventDate: "2026-01-05" });
    act(() => {
      vi.advanceTimersByTime(499);
    });
    expect(calls).toHaveLength(0);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].path).toBe(
      "/events/possible-duplicates?lat=48&lng=37&source_url=https%3A%2F%2Ft.me%2Fchannel%2F1&occurred_date=2026-01-05",
    );
    await act(async () => {
      calls[0].resolve([hit("1", "Existing geo")]);
    });
    expect(result.current).toEqual([hit("1", "Existing geo")]);
  });

  it("aborts the in-flight probe when an input changes", () => {
    const { rerender } = renderProbe();
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(calls).toHaveLength(1);
    expect(calls[0].signal.aborted).toBe(false);
    rerender({ ...baseProps, lat: "48.1" });
    expect(calls[0].signal.aborted).toBe(true);
  });

  it("keeps the previous hits when a later probe fails", async () => {
    const { result, rerender } = renderProbe();
    act(() => {
      vi.advanceTimersByTime(500);
    });
    await act(async () => {
      calls[0].resolve([hit("1", "Existing geo")]);
    });
    expect(result.current).toHaveLength(1);

    rerender({ ...baseProps, lat: "48.1" });
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(calls).toHaveLength(2);
    await act(async () => {
      calls[1].reject(new Error("429"));
    });
    // A transient failure must not wipe previously matched candidates.
    expect(result.current).toHaveLength(1);
    expect(result.current[0].title).toBe("Existing geo");
  });

  it("clears hits immediately when the coordinates go invalid", async () => {
    const { result, rerender } = renderProbe();
    act(() => {
      vi.advanceTimersByTime(500);
    });
    await act(async () => {
      calls[0].resolve([hit("1", "Existing geo")]);
    });
    expect(result.current).toHaveLength(1);

    rerender({ ...baseProps, lat: "" });
    expect(result.current).toEqual([]);
  });
});

describe("DuplicateMatchesList and duplicateMatchesHeading", () => {
  it("formats singular and plural dialog headings", () => {
    expect(duplicateMatchesHeading(1)).toBe("1 possibly related geolocation");
    expect(duplicateMatchesHeading(3)).toBe("3 possibly related geolocations");
  });

  it("renders a neutral list of compact event links opening in a new tab", () => {
    const { container } = render(
      <DuplicateMatchesList hits={[hit("e1", "Existing geo"), hit("e2", "Nearby strike")]} />,
    );
    expect(container.querySelector("section")).toBeNull();
    const first = screen.getByRole("link", { name: "Existing geo" });
    expect(first).toHaveAttribute("href", "/events/e1");
    expect(first).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("link", { name: "Nearby strike" })).toHaveAttribute("target", "_blank");
    expect(screen.getAllByText(/120 m/)).toHaveLength(2);
  });
});
