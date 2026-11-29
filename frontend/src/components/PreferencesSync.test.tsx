import { render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { clearDisplay, saveDisplay } from "@/lib/preferences";

import { apiFetch } from "@/test/apiStub";
import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import PreferencesSync from "./PreferencesSync";

const NOTHING_STORED = { palette: null, theme: null, help_tooltips: null };

function serverWith(stored: Record<string, unknown>) {
  return { display_stored: { ...NOTHING_STORED, ...stored } };
}

function patchBodies(): unknown[] {
  return apiFetch.mock.calls
    .filter(([, init]) => init?.method === "PATCH")
    .map(([, init]) => JSON.parse(init.body));
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("PreferencesSync", () => {
  beforeEach(() => {
    window.localStorage.setItem("vidit:palette", "rose");
    window.localStorage.setItem("vidit:theme", "light");
    authState.user = null;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("leaves the local cache alone while signed out", () => {
    render(<PreferencesSync />);

    expect(apiFetch).not.toHaveBeenCalled();
    expect(window.localStorage.getItem("vidit:palette")).toBe("rose");
  });

  it("lets a value the account saved win and rewrites the local cache", async () => {
    apiFetch.mockResolvedValue(
      serverWith({ palette: "blue", theme: "dark", help_tooltips: false }),
    );
    const { rerender } = render(<PreferencesSync />);

    authState.user = userRow({ id: "u1" });
    rerender(<PreferencesSync />);

    await waitFor(() => expect(window.localStorage.getItem("vidit:palette")).toBe("blue"));
    expect(window.localStorage.getItem("vidit:theme")).toBe("dark");
    expect(window.localStorage.getItem("vidit:help-hidden")).toBe("1");
    expect(document.documentElement.dataset.palette).toBe("blue");
    expect(patchBodies()).toEqual([]);
  });

  it("writes the browser's own value up where the account saved none", async () => {
    window.localStorage.setItem("vidit:display-owner", "u1");
    apiFetch.mockResolvedValue(serverWith({ palette: "violet" }));
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await waitFor(() => expect(patchBodies()).toEqual([{ display: { theme: "light" } }]));
    // The saved palette still wins; the unsaved theme keeps this browser's choice.
    expect(window.localStorage.getItem("vidit:palette")).toBe("violet");
    expect(window.localStorage.getItem("vidit:theme")).toBe("light");
  });

  it("adopts a cache that carries no owner and tags it with the account", async () => {
    apiFetch.mockResolvedValue(serverWith({}));
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await waitFor(() =>
      expect(patchBodies()).toEqual([{ display: { palette: "rose", theme: "light" } }]),
    );
    expect(window.localStorage.getItem("vidit:display-owner")).toBe("u1");
  });

  it("never uploads another account's cache, and clears it for this one", async () => {
    window.localStorage.setItem("vidit:display-owner", "someone-else");
    window.localStorage.setItem("vidit:help-hidden", "1");
    apiFetch.mockResolvedValue(serverWith({ palette: "blue" }));
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await waitFor(() => expect(window.localStorage.getItem("vidit:palette")).toBe("blue"));
    await flush();
    expect(patchBodies()).toEqual([]);
    expect(window.localStorage.getItem("vidit:theme")).toBeNull();
    expect(window.localStorage.getItem("vidit:help-hidden")).toBeNull();
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(window.localStorage.getItem("vidit:display-owner")).toBe("u1");
  });

  it("touches neither side when the payload carries no stored values", async () => {
    apiFetch.mockResolvedValue([]);
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    await flush();
    expect(patchBodies()).toEqual([]);
    expect(window.localStorage.getItem("vidit:theme")).toBe("light");
  });

  it("uploads nothing when neither side saved a value", async () => {
    window.localStorage.clear();
    apiFetch.mockResolvedValue(serverWith({}));
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    await flush();
    expect(patchBodies()).toEqual([]);
    expect(window.localStorage.getItem("vidit:theme")).toBeNull();
  });

  it("does not undo a change made while the pull was in flight", async () => {
    let answer: (value: unknown) => void = () => {};
    apiFetch.mockImplementation((_path: string, init?: RequestInit) =>
      init?.method === "PATCH"
        ? Promise.resolve({})
        : new Promise((resolve) => {
            answer = resolve;
          }),
    );
    authState.user = userRow({ id: "u1" });
    render(<PreferencesSync />);

    await saveDisplay("u1", { palette: "emerald" });
    answer(serverWith({ palette: "blue", theme: "dark" }));
    await flush();

    expect(window.localStorage.getItem("vidit:palette")).toBe("emerald");
    expect(window.localStorage.getItem("vidit:theme")).toBe("light");
  });

  it("does not throw in saveDisplay or clearDisplay when localStorage throws", async () => {
    const securityError = () => {
      throw new DOMException("Blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(securityError);
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(securityError);
    apiFetch.mockResolvedValue({});

    await expect(saveDisplay("u1", { palette: "blue" })).resolves.toEqual({});
    expect(() => clearDisplay()).not.toThrow();
  });
});
