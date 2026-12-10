"use client";

import { useParams } from "next/navigation";

import { RecordSubtitle } from "@/components/records/RecordBadges";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { SiteKindPill } from "@/components/sites/SiteBadges";
import { SiteBody } from "@/components/sites/SiteBody";
import { LinkedEvents } from "@/components/sites/SiteEventLists";
import { useSiteActions } from "@/components/sites/useSiteActions";
import { useApiResource } from "@/hooks/useApiResource";
import { sitePath, type Site } from "@/lib/sites";

/**
 * A site's page, on the event page's frame: the title section and the pinned actions on
 * `PageShell` (the version selector first, as on the event page), then `SiteBody`, its Sources
 * section followed by the Linked events section, newest first by date on the ground.
 */
export default function SitePage() {
  const params = useParams();
  const siteId = typeof params.id === "string" ? params.id : "";
  const { data: site, error, refetch } = useApiResource<Site>(siteId ? sitePath(siteId) : null);
  const actions = useSiteActions({ site, onChanged: refetch });

  if (error) return <PageError error={error} onRetry={refetch} backHref="/map" />;
  if (!site) return <PageLoading />;

  return (
    <PageShell
      back
      backFallback="/map"
      title={site.name}
      subtitle={
        <RecordSubtitle
          byline={<AuthorByline author={site.owner} avatar />}
          kind="site"
          badges={<SiteKindPill kind={site.kind} />}
        />
      }
      stickyActions={actions.pinned}
      headerSide={null}
    >
      {actions.panels}
      <SiteBody
        site={site}
        sourcesAction={actions.sourcesAction}
        sourceControls={actions.sourceControls}
        linked={<LinkedEvents events={site.linked_events} action={actions.linkEventAction} />}
      />
    </PageShell>
  );
}
