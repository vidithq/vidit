"use client";

import { Suspense, useEffect } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { PageLoading } from "@/components/ui/PageShell";
import { skipBackRecord } from "@/lib/navigation";
import { detectionsQueueHref } from "@/lib/routes";

export default function DetectionReviewRedirectPage() {
  return (
    <Suspense fallback={<PageLoading />}>
      <RedirectBody />
    </Suspense>
  );
}

/**
 * Legacy `/detections/review` address: redirects straight to the unified detections review
 * workspace at `/profile/[username]/detections`, preserving `?id=` when present.
 */
function RedirectBody() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const username = typeof params.username === "string" ? params.username : "";
  const id = searchParams.get("id") ?? undefined;

  useEffect(() => {
    if (!username) return;
    skipBackRecord();
    router.replace(detectionsQueueHref(username, id));
  }, [username, id, router]);

  return <PageLoading />;
}
