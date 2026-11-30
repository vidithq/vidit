"use client";

import type { ReactNode } from "react";

import { SectionHeader } from "@/components/records/SectionHeader";
import { DetailCard } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { useApiResource } from "@/hooks/useApiResource";
import { siteItem } from "@/components/items";
import {
  SITE_MARGIN_KM,
  eventSiteLinksPath,
  type EventSiteLink,
} from "@/lib/sites";
import type { EventDetail } from "@/types";
import { LinkEffectPill } from "./SiteBadges";

/** The site picker's suggestions line: the sites near the event. */
export const NEAR_SITES_COPY = { label: `Sites within ${SITE_MARGIN_KM} km of the event` };

/** The words of a site search, in the dialog and in the forms. */
export const SITE_SEARCH_COPY = {
  label: "Search a site by name",
  placeholder: "Search a site by name",
};

/**
 * The linked sites block for the event page side column: each site the event is linked to, as
 * a compact `<Item>` with the effect the event shows there as its badge. Null while the event
 * has no link or is still loading. Linking and editing links live on `/events/[id]/edit`.
 */
export function useEventSites(event: EventDetail | null): {
  block: ReactNode;
} {
  const links = useApiResource<EventSiteLink[]>(event ? eventSiteLinksPath(event.id) : null);

  if (!event) return { block: null };

  const rows = links.data ?? [];

  const block = (rows.length > 0 || links.error) && (
    <SectionHeader
      name="sites"
      slot={{
        content: (
          <DetailCard>
            {links.error && <ErrorNotice error={links.error} className="m-3" />}
            {rows.length > 0 && (
              <ul className="space-y-1 px-4 py-3">
                {rows.map((row) => (
                  <li key={row.site.id}>
                    <Item
                      variant="compact"
                      {...siteItem(row.site)}
                      badge={<LinkEffectPill effect={row.effect} />}
                    />
                  </li>
                ))}
              </ul>
            )}
          </DetailCard>
        ),
      }}
    />
  );

  return { block };
}
