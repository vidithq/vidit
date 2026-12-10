"use client";

import { SourceForm } from "@/components/sources/SourceForm";
import { PageLoading } from "@/components/ui/PageShell";
import { useRequireAuth } from "@/hooks/useRequireAuth";

export default function NewSourcePage() {
  const { user, loading } = useRequireAuth();
  if (loading || !user) return <PageLoading />;
  return <SourceForm mode="create" />;
}
