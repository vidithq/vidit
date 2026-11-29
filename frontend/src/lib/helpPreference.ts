"use client";

import { createClientStore } from "./clientStorage";
import { DISPLAY_DEFAULTS } from "./api-constants";

/**
 * Display preference: whether the `?` field-help affordances (see `FieldHelp`) are hidden.
 * The signed-in analyst's value lives on the server as `help_tooltips` (`lib/preferences.ts`);
 * `localStorage` holds the local cache read synchronously.
 */
export const HELP_PREF_EVENT = "vidit:help-hidden-changed";

const store = createClientStore<boolean>({
  key: "vidit:help-hidden",
  event: HELP_PREF_EVENT,
  fallback: !DISPLAY_DEFAULTS.help_tooltips,
  parse: (value) => (value === "1" ? true : value === "0" ? false : null),
  serialize: (hidden) => (hidden ? "1" : "0"),
});

export const getHelpHidden = store.get;
export const getSavedHelpHidden = store.saved;
export const clearHelpHidden = store.clear;
export const setHelpHidden = store.set;
export function useHelpHidden(): boolean {
  return store.useValue();
}
