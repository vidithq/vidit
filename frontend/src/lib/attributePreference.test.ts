import { afterEach, describe, expect, it, vi } from "vitest";

import { createAttributePreference } from "./attributePreference";

type Choice = "a" | "b";

function makePref() {
  return createAttributePreference<Choice>({
    key: "vidit:test-pref",
    attribute: "testPref",
    event: "vidit:test-pref-changed",
    fallback: "a",
    isValid: (v): v is Choice => v === "a" || v === "b",
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  delete document.documentElement.dataset.testPref;
});

describe("createAttributePreference", () => {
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
});
