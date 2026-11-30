"use client";

import { Suspense, useEffect } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { PageLoading } from "@/components/ui/PageShell";
import { skipBackRecord } from "@/lib/navigation";
import { draftsHref } from "@/lib/routes";

/**
 * Legacy `/detections` and `/detections/review` redirect: forwards straight to the unified
 * drafts workspace at `/profile/[username]/drafts`, preserving `?id=` when present.
 */
export function DraftsRedirect() {
  return (
    <Suspense fallback={<PageLoading />}>
      <RedirectBody />
    </Suspense>
  );
}

function RedirectBody() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const username = typeof params.username === "string" ? params.username : "";
  const id = searchParams.get("id") ?? undefined;

  useEffect(() => {
    if (!username) return;
    skipBackRecord();
    router.replace(draftsHref(username, id));
  }, [username, id, router]);

  return <PageLoading />;
}
