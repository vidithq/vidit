"use client";

import type { ReactNode } from "react";
import { useAuth } from "@/contexts/AuthContext";

/** Renders children only when a session is active, keeping signed-in links hidden on public pages. */
export function SignedInOnly({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading || !user) return null;
  return <>{children}</>;
}
