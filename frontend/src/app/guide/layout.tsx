"use client";

import type { ReactNode } from "react";
import { PageLoading } from "@/components/ui/PageShell";
import { useRequireAuth } from "@/hooks/useRequireAuth";

// Client guard backing the edge wall in `proxy.ts`: catches stale session cookies whose `/auth/me`
// check returns 401 so signed-out visitors never read `/guide` or `/guide/*`.
export default function GuideLayout({ children }: { children: ReactNode }) {
  const { user, loading } = useRequireAuth();

  if (loading || !user) return <PageLoading />;

  return <>{children}</>;
}
