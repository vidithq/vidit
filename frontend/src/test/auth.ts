import { vi } from "vitest";
import type { User } from "@/types";

/** The analyst most tests sign in as, and the owner of `eventDetail`'s event. */
export const ANA = { id: "u1", username: "ana" };

/** Full `User` payload for an analyst, changed by `overrides`. */
export const userRow = (overrides: Partial<User> = {}): User => ({
  id: ANA.id,
  username: ANA.username,
  email: `${ANA.username}@example.test`,
  bio: null,
  avatar_url: null,
  external_links: {},
  created_at: "2026-01-01T00:00:00Z",
  is_admin: false,
  x_handle: null,
  needs_terms_acceptance: false,
  ...overrides,
});

/** The `useAuth()` value of a signed-in analyst; `user` overrides the default id and email. */
export function signedInAs(username: string, user: Partial<User> = {}) {
  return {
    user: userRow({ id: `id-${username}`, username, email: `${username}@example.test`, ...user }),
    loading: false,
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
    sessionEnded: false,
    dismissSessionEnded: vi.fn(),
  };
}

/** The `useAuth()` value of a visitor with no session. */
export function signedOut() {
  return {
    user: null,
    loading: false,
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
    sessionEnded: false,
    dismissSessionEnded: vi.fn(),
  };
}
