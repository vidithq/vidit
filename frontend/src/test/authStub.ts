import { vi } from "vitest";

import type { User } from "@/types";

export const login = vi.fn();
export const logout = vi.fn();
export const refresh = vi.fn();
export const dismissSessionEnded = vi.fn();

export const authState = {
  user: null as User | null,
  loading: false,
  isAdmin: false,
  adminLoading: false,
  sessionEnded: false,
};

export function resetAuthStub(): void {
  authState.user = null;
  authState.loading = false;
  authState.isAdmin = false;
  authState.adminLoading = false;
  authState.sessionEnded = false;
}

/** Stands in for `@/contexts/AuthContext` with configurable `authState` and spies. Mock it with
 *  `vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"))`. */
export const useAuth = vi.fn(() => ({
  user: authState.user,
  loading: authState.loading,
  login,
  logout,
  refresh,
  sessionEnded: authState.sessionEnded,
  dismissSessionEnded,
}));

export const useOptionalAuth = () => useAuth();

export const useAdmin = vi.fn(() => ({
  isAdmin: authState.isAdmin,
  loading: authState.adminLoading,
}));
