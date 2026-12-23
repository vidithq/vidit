"use client";

import type { ComponentProps } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { PageShell } from "@/components/ui/PageShell";
import { GUIDE_ROUTES } from "@/lib/routes";

type PublicGuideShellProps = Omit<ComponentProps<typeof PageShell>, "back" | "backFallback">;

/**
 * Shell for public reference guides (`/methodology`, `/import`, `/bot`).
 * Routes the Back fallback to `/guide` when signed in and `/` when signed out.
 */
export function PublicGuideShell(props: PublicGuideShellProps) {
  const { user } = useAuth();
  return <PageShell {...props} back backFallback={user ? GUIDE_ROUTES.hub : "/"} />;
}
