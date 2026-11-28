"use client";

import { useParams, useRouter } from "next/navigation";
import Link from "next/link";

import { CaseDetailsForm } from "@/components/cases/CaseDetailsForm";
import { PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useCaseSequence } from "@/hooks/useCaseSequence";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import {
  addEventToCase,
  caseHref,
  removeEventFromCase,
  updateCase,
  type Case,
  type CaseDescription,
  type CaseWriteMeta,
} from "@/lib/cases";

/**
 * Owner edit of one case, using the create page's form. The save writes the
 * difference from the opening set through the idempotent membership routes (one
 * `PUT` per row added, one `DELETE` per row removed). Dropping the case
 * lives on the case page. A non-owner gets the refusal before the form.
 */
export default function EditCasePage() {
  const params = useParams();
  const router = useRouter();
  const { user, loading: authLoading } = useRequireAuth();
  const id = typeof params.id === "string" ? params.id : "";

  const { data: caseRecord, error, refetch } = useApiResource<Case>(
    user && id ? `/cases/${id}` : null,
  );

  // Baseline for the picker's first block and the save diff, read like the case page does.
  const { items, error: itemsError } = useCaseSequence(id);

  const save = useMutation(
    // Details first, then memberships in order; the first refusal stops the walk and the banner names it.
    async (
      title: string,
      description: CaseDescription,
      eventIds: string[],
      meta?: CaseWriteMeta,
    ) => {
      if (meta !== undefined) {
        await updateCase(id, title, description, meta);
      } else {
        await updateCase(id, title, description);
      }
      const before = new Set((items ?? []).map((item) => item.id));
      const after = new Set(eventIds);
      for (const eventId of eventIds) {
        if (!before.has(eventId)) await addEventToCase(id, eventId);
      }
      for (const eventId of before) {
        if (!after.has(eventId)) await removeEventFromCase(id, eventId);
      }
    },
    {
      fallback: "Failed to save the case",
      onSuccess: () => router.push(caseHref(id)),
    },
  );

  if (authLoading || !user) return <PageLoading />;
  if (error) return <PageError error={error} onRetry={refetch} backHref="/map" />;
  if (itemsError) return <PageError error={itemsError} backHref="/map" />;
  if (!caseRecord) return <PageLoading />;

  // Writes are owner-only (backend 403); refuse before the form.
  if (user.id !== caseRecord.owner.id) {
    return (
      <PageShell back title="Edit case">
        <p className="text-sm text-neutral-400">
          You can only edit your own cases.{" "}
          <Link href={caseHref(caseRecord.id)} className={TEXT_LINK}>
            View this case
          </Link>
          .
        </p>
      </PageShell>
    );
  }

  // The form seeds its picker once: mounting it on an unknown set would make the first save strip the caseRecord.
  if (items === null) return <PageLoading />;

  return (
    <CaseDetailsForm
      title="Edit case"
      owner={caseRecord.owner}
      backFallback={caseHref(caseRecord.id)}
      username={user.username}
      initialTitle={caseRecord.title}
      initialDescription={caseRecord.description}
      initialEvents={items}
      initialTagIds={caseRecord.tags.map((t) => t.id)}
      initialConflictIds={(caseRecord.conflicts ?? []).map((c) => c.id)}
      initialTopics={caseRecord.topics ?? []}
      initialLicense={caseRecord.license ?? ""}
      submitLabel="Save case"
      submitAction="save"
      busy={save.loading}
      error={save.error}
      onSubmit={(title, description, eventIds, meta) =>
        void save.run(title, description, eventIds, meta)
      }
      onCancel={() => router.push(caseHref(caseRecord.id))}
    />
  );
}
