"use client";

import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useCallback,
  ReactNode,
} from "react";
import type { User } from "@/types";
import { ApiError, apiFetch } from "@/lib/api";
import { hasSessionCookie } from "@/lib/auth";
import { hardNavigate } from "@/lib/navigation";
import { clearDisplay } from "@/lib/preferences";
import { markSessionHeld, onSessionRejected, takeEndedSession } from "@/lib/session";

interface AuthContextType {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Re-pull the user from /auth/me (used by /confirm-registration after the session cookie is set). */
  refresh: () => Promise<void>;
  /** True once a session ended without a sign-out: the server rejected it, or a load found it
   *  gone. Holds until the reader signs in again or dismisses the notice. */
  sessionEnded: boolean;
  dismissSessionEnded: () => void;
}

const AuthContext = createContext<AuthContextType | null>(null);

type AuthProbeResult =
  | { kind: "user"; user: User }
  | { kind: "signedOut" }
  | { kind: "transientError" };

async function probeSession(retryOnTransient = true): Promise<AuthProbeResult> {
  // No JS-visible session cookie: skip /auth/me, whose 401 reads as "site is broken" in the
  // console and pads Sentry breadcrumbs. `hasSessionCookie` tracks the HttpOnly session's
  // lifecycle (see `lib/auth.ts`).
  if (!hasSessionCookie()) return { kind: "signedOut" };
  try {
    const me = await apiFetch<User>("/auth/me");
    return { kind: "user", user: me };
  } catch (err) {
    // Only 401/403 means logged out. Anything else (5xx, network, CORS preflight) is
    // transient, and nulling the user would bounce analysts out of a working session on
    // gated pages: retry once after a delay.
    const isAuthFailure =
      err instanceof ApiError && (err.status === 401 || err.status === 403);
    if (!isAuthFailure && retryOnTransient) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      return probeSession(false);
    }
    return isAuthFailure ? { kind: "signedOut" } : { kind: "transientError" };
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUserState] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [sessionEnded, setSessionEnded] = useState(false);
  // Bumped on every login/logout so a late pre-login /me response can't overwrite newer state.
  const stateVersion = useRef(0);
  // Read by the session listener: set with the user, not from an effect, so a rejection landing
  // between the commit and its effects never reads a stale value.
  const signedIn = useRef(false);
  const setUser = useCallback((next: User | null) => {
    signedIn.current = next !== null;
    if (next) markSessionHeld(true);
    setUserState(next);
  }, []);
  // Boot found no live session: one this browser held ended without a sign-out.
  const settleSignedOut = useCallback(() => {
    setUser(null);
    if (takeEndedSession()) setSessionEnded(true);
  }, [setUser]);

  const applyProbe = useCallback(
    (version: number, result: AuthProbeResult) => {
      if (version !== stateVersion.current) return;
      if (result.kind === "user") setUser(result.user);
      else if (result.kind === "signedOut") settleSignedOut();
      setLoading(false);
    },
    [setUser, settleSignedOut],
  );

  const fetchUser = useCallback(async () => {
    const version = stateVersion.current;
    const result = await probeSession();
    applyProbe(version, result);
  }, [applyProbe]);

  useEffect(() => {
    let active = true;
    const version = stateVersion.current;
    void probeSession().then((result) => {
      if (active) applyProbe(version, result);
    });
    return () => {
      active = false;
    };
  }, [applyProbe]);

  // A 401 on any call that needs the session (`lib/session.ts`) re-reads /auth/me once, however
  // many calls failed together. A 401 there too ends the session: the reader is signed out and
  // told so. Anything else (the user back, a 5xx, a network error) leaves the state alone, so a
  // backend hiccup never signs anyone out.
  const rechecking = useRef(false);
  useEffect(
    () =>
      onSessionRejected(() => {
        if (!signedIn.current) return false;
        if (rechecking.current) return true;
        rechecking.current = true;
        const version = stateVersion.current;
        apiFetch<User>("/auth/me")
          .then(
            (me) => {
              if (version === stateVersion.current) setUser(me);
            },
            (err) => {
              if (version !== stateVersion.current) return;
              if (err instanceof ApiError && err.status === 401) {
                stateVersion.current += 1;
                setUser(null);
                markSessionHeld(false);
                setSessionEnded(true);
              }
            },
          )
          .finally(() => {
            rechecking.current = false;
          });
        return true;
      }),
    [setUser],
  );

  const login = async (email: string, password: string) => {
    const me = await apiFetch<User>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    stateVersion.current += 1;
    setUser(me);
    setSessionEnded(false);
    setLoading(false);
  };

  const logout = async () => {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // Drop local state even if the server call fails.
    }
    stateVersion.current += 1;
    setUser(null);
    setLoading(false);
    markSessionHeld(false);
    // The display cache belongs to the account leaving; the next one on this browser starts clean.
    clearDisplay();
    // Hard navigate here, not in each caller: consistent destination, and it wipes in-memory
    // state (map, filters, caches) so the next session starts clean.
    if (typeof window !== "undefined") {
      hardNavigate("/login");
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        logout,
        refresh: fetchUser,
        sessionEnded,
        dismissSessionEnded: () => setSessionEnded(false),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

export function useOptionalAuth() {
  return useContext(AuthContext);
}

interface AdminValue {
  isAdmin: boolean;
  /** True until the session resolves, so an admin sees no "not allowed" flash. */
  loading: boolean;
}

/** Whether the signed-in analyst is a site admin, read from the `/auth/me` session. */
export function useAdmin(): AdminValue {
  const { user, loading } = useAuth();
  return { isAdmin: user?.is_admin === true, loading };
}
