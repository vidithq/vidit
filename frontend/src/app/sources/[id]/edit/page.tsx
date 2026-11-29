"use client";

import { useParams } from "next/navigation";

import { StandaloneSourceForm } from "@/components/sources/StandaloneSourceForm";
import { PageError, PageLoading } from "@/components/ui/PageShell";
import { useApiResource } from "@/hooks/useApiResource";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { sourceHref } from "@/lib/routes";
import type { StandaloneSourceDetail } from "@/lib/sources";

export default function EditSourcePage() {
  const params = useParams();
  const id = typeof params.id === "string" ? params.id : "";
  const { user, loading: authLoading } = useRequireAuth();

  const { data: source, error, refetch } = useApiResource<StandaloneSourceDetail>(
    id ? `/sources/${encodeURIComponent(id)}` : null,
  );

  if (authLoading || !user) return <PageLoading />;
  if (error) {
    return (
      <PageError
        error={error}
        onRetry={refetch}
        backHref={sourceHref(id)}
        backLabel="Back to source"
      />
    );
  }
  if (!source) return <PageLoading />;

  if (!source.can_edit) {
    return (
      <PageError
        error="Only the owner can edit this source."
        backHref={sourceHref(source.id)}
        backLabel="Back to source"
      />
    );
  }

  return <StandaloneSourceForm mode="edit" initial={source} />;
}
