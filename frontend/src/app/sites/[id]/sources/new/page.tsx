"use client";

import { useId, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";

import { usePublishAction } from "@/components/records/PublishActions";
import { RecordShell } from "@/components/records/RecordShell";
import { SiteLocation } from "@/components/sites/SiteLocation";
import { SiteSourceEditor, SiteWriteActions, useSiteSourceDraft } from "@/components/sites/SiteSourceEditor";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { PageColumns, PageError, PageLoading } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { fileSiteSource, latestSource, siteHref, sitePath, type Site } from "@/lib/sites";
import { sourceName, sourceWriteError } from "@/lib/sources";

export default function FileSiteSourcePage() {
  const formId = useId();
  const params = useParams();
  const router = useRouter();
  const { user, loading } = useRequireAuth();
  const siteId = typeof params.id === "string" ? params.id : "";
  const { data: site, error, refetch } = useApiResource<Site>(siteId ? sitePath(siteId) : null);
  const draft = useSiteSourceDraft();
  const [attempt, setAttempt] = useState(0);
  const write = useMutation(() => fileSiteSource(siteId, draft.payload()), {
    fallback: "The source was not filed. Try again.",
    onError: sourceWriteError,
    onSuccess: () => router.push(siteHref(siteId)),
  });

  const action = usePublishAction({
    check: () => {
      setAttempt((n) => n + 1);
      if (draft.missing.length > 0) return false;
      write.setError(draft.held);
      return draft.held === null;
    },
    write: () => void write.run(),
  });

  if (error) return <PageError error={error} onRetry={refetch} backHref="/map" />;
  if (loading || !user || !site) return <PageLoading />;

  const subtitle = (
    <span className="text-sm text-neutral-400">
      On{" "}
      <Link href={siteHref(site.id)} className={TEXT_LINK}>
        {site.name}
      </Link>
    </span>
  );

  return (
    <RecordShell
      backFallback={siteHref(site.id)}
      title="File a source"
      subtitle={subtitle}
      actions={{
        pinned: (
          <SiteWriteActions
            action={action}
            label="File the source"
            busyLabel="Filing…"
            icon="fileSource"
            missing={draft.missing}
            busy={write.loading}
            error={write.error}
            form={formId}
          />
        ),
        below: <IncompleteFormAnnouncer attempt={attempt} missing={attempt > 0 ? draft.missing : []} />,
      }}
      form={{
        id: formId,
        noValidate: true,
        onSubmit: (e) => {
          e.preventDefault();
          if (!write.loading) action.attempt();
        },
      }}
    >
      <PageColumns
        main={
          <section>
            <SectionEyebrow title="Satellite source" concept="site_source" besideScroller />
            <SiteSourceEditor state={draft} flagged={attempt > 0} name={sourceName(site.sources.length)} />
          </section>
        }
        side={
          <section>
            <SectionEyebrow title="Current zone" concept="site_zone" besideScroller />
            <SiteLocation site={site} source={latestSource(site.sources)} goToField />
          </section>
        }
      />
    </RecordShell>
  );
}
