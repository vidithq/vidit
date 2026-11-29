"use client";

import { StandaloneSourceForm } from "@/components/sources/StandaloneSourceForm";
import { PageLoading } from "@/components/ui/PageShell";
import { useRequireAuth } from "@/hooks/useRequireAuth";

export default function NewSourcePage() {
  const { user, loading } = useRequireAuth();
  if (loading || !user) return <PageLoading />;
  return <StandaloneSourceForm mode="create" />;
}
