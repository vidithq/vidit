"use client";

/**
 * Light / dark theme preference, independent of the accent palette ([`palette.ts`](./palette.ts)):
 * dark is the default, `light` reflects `data-theme="light"` onto `<html>`.
 */
import { createClientStore } from "./clientStorage";
import type { components } from "./api-types";
import { DISPLAY_DEFAULTS } from "./api-constants";

export type ThemeId = components["schemas"]["DisplayPreferences"]["theme"];

export const DEFAULT_THEME: ThemeId = DISPLAY_DEFAULTS.theme;
export const THEME_EVENT = "vidit:theme-changed";

const THEME_IDS = { dark: null, light: null } satisfies Record<ThemeId, null>;

function parseThemeId(value: unknown): ThemeId | null {
  return typeof value === "string" && Object.keys(THEME_IDS).includes(value)
    ? (value as ThemeId)
    : null;
}

const store = createClientStore<ThemeId>({
  key: "vidit:theme",
  attribute: "theme",
  event: THEME_EVENT,
  fallback: DEFAULT_THEME,
  parse: parseThemeId,
});

export const getTheme = store.get;
export const getSavedTheme = store.saved;
export const setTheme = store.set;
export const clearTheme = store.clear;
export function useTheme(): ThemeId {
  return store.useValue();
}
