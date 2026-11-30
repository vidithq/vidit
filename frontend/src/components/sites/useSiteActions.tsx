"use client";

import { Fragment, useState, type ReactNode } from "react";
import Link from "next/link";
import { Eye, SquarePen } from "lucide-react";

import { useAdmin, useAuth } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import { setSiteModeration } from "@/lib/admin";
import { apiFetch } from "@/lib/api";
import {
  contourOfSource,
  isSiteLinkable,
  linkEventToSite,
  ownsSite,
  removeSiteSource,
  siteEditHref,
  siteFileSourceHref,
  siteHref,
  siteVersioned,
  type Site,
  type SiteSource,
} from "@/lib/sites";
import { searchPickableEvents } from "@/lib/cases";
import { formatDate } from "@/lib/format";
import { eventItem } from "@/components/items";
import type { EventDetail } from "@/types";
import { VersionSelector } from "@/components/records/VersionSelector";
import { ShareControl } from "@/components/share/ShareControl";
import { useReportContent } from "@/components/report/useReportContent";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { IconLink } from "@/components/ui/IconLink";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { WithheldBanner } from "@/components/WithheldBanner";
import { LinkDialog } from "./LinkDialog";
import { SatelliteSourcesOffer, fileOffered, useSatelliteOffer } from "./SatelliteSourcesOffer";
import { removeSourceLabel } from "./SiteSourceBlock";
import { useApiResource } from "@/hooks/useApiResource";

/** The analyst's published events whose title matches, less those already linked. */
async function searchOwnEvents(username: string, q: string, exclude: ReadonlySet<string>) {
  const { items } = await searchPickableEvents(username, q);
  return items
    .filter((e) => isSiteLinkable(e) && !exclude.has(e.id))
    .map((e) => ({
      id: e.id,
      item: { ...eventItem(e), href: undefined },
      meta: e.occurred_date ? formatDate(e.occurred_date) : "Undated",
    }));
}

/** The picked event's satellite sources, read once it is picked. */
function PickedEventOffer({
  eventId,
  offer,
}: {
  eventId: string;
  offer: ReturnType<typeof useSatelliteOffer>;
}) {
  const { data } = useApiResource<EventDetail>(`/events/${encodeURIComponent(eventId)}`);
  if (!data) return null;
  return (
    <SatelliteSourcesOffer
      sources={data.sources}
      picked={offer.forEvent(eventId)}
      onToggle={(id) => offer.toggle(eventId, id)}
    />
  );
}

/**
 * The controls of one site, assembled once in the unified record order: one pinned icon row
 * (the version selector for every reader, Edit for the owner, Share for every reader, Withhold
 * or Restore for an admin, Report last for every reader except the owner), section-level
 * actions (`sourcesAction` in the Sources header, `linkEventAction` in the Linked events header)
 * for any signed-in analyst on a live site, and the panels they open. `sourceControls` gives
 * a source's filer its Remove, off while the source carries a contour. Withhold and Remove
 * confirm in place; Restore acts at once. A refusal of either shows in the panels.
 */
export function useSiteActions({
  site,
  onChanged,
}: {
  site: Site | null;
  onChanged: () => void;
}): {
  pinned: ReactNode;
  panels: ReactNode;
  sourcesAction: ReactNode;
  linkEventAction: ReactNode;
  sourceControls: (source: SiteSource) => ReactNode;
} {
  const { user } = useAuth();
  const { isAdmin } = useAdmin();
  const report = useReportContent("site", site?.id ?? "");
  const [linking, setLinking] = useState(false);
  const offer = useSatelliteOffer();
  const removeSource = useMutation(
    (siteId: string, sourceId: string) => removeSiteSource(siteId, sourceId),
    { fallback: "The source was not removed. Try again.", onSuccess: onChanged },
  );
  const moderate = useMutation((siteId: string, hide: boolean) => setSiteModeration(siteId, hide), {
    fallback: "The moderation failed. Try again.",
    onSuccess: onChanged,
  });

  if (!site) {
    return {
      pinned: null,
      panels: null,
      sourcesAction: null,
      linkEventAction: null,
      sourceControls: () => null,
    };
  }

  const owner = ownsSite(site, user?.id);
  const withheld = site.hidden_at !== null;
  const linked = new Set(site.linked_events.map((e) => e.id));
  const error = removeSource.error ?? moderate.error;

  const sourceControls = (source: SiteSource) =>
    user?.id === source.author?.id && (
      <ConfirmButton
        icon
        label={removeSourceLabel(source, contourOfSource(site.contours, source.id) !== null)}
        disabled={contourOfSource(site.contours, source.id) !== null || removeSource.loading}
        onConfirm={() => removeSource.run(site.id, source.id)}
      />
    );

  const sourcesAction =
    user && !withheld ? (
      <Link href={siteFileSourceHref(site.id)} className={buttonClasses("ghost")}>
        <ActionIcon action="add" />
        Add source
      </Link>
    ) : null;

  const linkEventAction =
    user && !withheld ? (
      <Button
        action="link"
        variant="ghost"
        aria-haspopup="dialog"
        onClick={() => setLinking(true)}
      >
        Link event
      </Button>
    ) : null;

  const icons = [
    <VersionSelector key="versions" record={siteVersioned(site)} selected={site.version_no} />,
    owner && (
      <IconLink
        key="edit"
        href={siteEditHref(site.id)}
        label="Edit"
        title="Edit (saves a new version)"
        icon={<SquarePen size={14} />}
      />
    ),
    <ShareControl key="share" path={siteHref(site.id)} title={site.name} />,
    isAdmin &&
      (withheld ? (
        <Button
          key="moderate"
          icon
          variant="ghost"
          aria-label="Restore the site"
          disabled={moderate.loading}
          onClick={() => void moderate.run(site.id, false)}
        >
          <Eye size={14} />
        </Button>
      ) : (
        <ConfirmButton
          key="moderate"
          icon
          action="hide"
          label="Withhold the site"
          disabled={moderate.loading}
          onConfirm={() => moderate.run(site.id, true)}
        />
      )),
    !owner && <Fragment key="report">{report.trigger}</Fragment>,
  ].filter(Boolean);

  const pinned = (
    <div role="group" aria-label="Site actions" className="flex flex-wrap items-center justify-end gap-1.5">
      {icons}
    </div>
  );

  const panels = (
    <>
      {site.hidden_at && <WithheldBanner since={site.hidden_at} noun="site" />}
      {!owner && report.panel}
      {error && <ErrorNotice error={error} />}
      {linking && user && (
        <LinkDialog
          title="Link one of my events"
          intro="Pick one of your published events, then say what it shows at this site. The link holds even when the event lies outside the zone."
          pickLabel="Event"
          searchLabel="Search your events by title"
          searchPlaceholder="Search your events by title"
          search={(q) => searchOwnEvents(user.username, q, linked)}
          extra={(picked) => <PickedEventOffer eventId={picked.id} offer={offer} />}
          onLink={async (event, effect) => {
            await linkEventToSite(event.id, site.id, effect);
            onChanged();
            const picks = offer.forEvent(event.id);
            if (picks.size > 0) {
              const detail = await apiFetch<EventDetail>(`/events/${encodeURIComponent(event.id)}`);
              await fileOffered(site.id, detail.sources, picks);
              onChanged();
            }
          }}
          onClose={() => setLinking(false)}
        />
      )}
    </>
  );

  return { pinned, panels, sourcesAction, linkEventAction, sourceControls };
}
