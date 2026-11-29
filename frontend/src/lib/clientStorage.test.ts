import { afterEach, describe, expect, it, vi } from "vitest";

import { createClientStore } from "./clientStorage";

type Choice = "a" | "b";

function makePref() {
  return createClientStore<Choice>({
    key: "vidit:test-pref",
    attribute: "testPref",
    event: "vidit:test-pref-changed",
    fallback: "a",
    parse: (v): Choice | null => (v === "a" || v === "b" ? v : null),
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  delete document.documentElement.dataset.testPref;
});

describe("createClientStore", () => {
  it("returns the in-memory value when localStorage.setItem throws QuotaExceededError", () => {
    window.localStorage.setItem("vidit:test-pref", "a");
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });

    const pref = makePref();
    pref.set("b");

    expect(pref.saved()).toBe("b");
    expect(pref.get()).toBe("b");
    expect(document.documentElement.dataset.testPref).toBe("b");
  });

  it("returns null after clear even when removeItem throws after a failed setItem", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new DOMException("SecurityError", "SecurityError");
    });

    const pref = makePref();
    pref.set("b");
    expect(pref.get()).toBe("b");

    pref.clear();
    expect(pref.saved()).toBeNull();
    expect(pref.get()).toBe("a");
  });

  it("caches parsed JSON snapshots until the underlying raw string changes", () => {
    const store = createClientStore<{ count: number }>({
      key: "vidit:test-json",
      format: "json",
      fallback: { count: 0 },
      parse: (v) =>
        v && typeof v === "object" && typeof (v as { count?: unknown }).count === "number"
          ? { count: (v as { count: number }).count }
          : null,
    });

    window.localStorage.setItem("vidit:test-json", JSON.stringify({ count: 3 }));
    const first = store.get();
    expect(first).toEqual({ count: 3 });
    expect(store.get()).toBe(first);

    window.localStorage.setItem("vidit:test-json", "not json");
    expect(store.get()).toEqual({ count: 0 });
  });
});
