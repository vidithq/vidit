"use client";

import { useState, type ReactNode } from "react";

import { SectionHeader } from "@/components/records/SectionHeader";
import { Button } from "@/components/ui/Button";
import { DetailCard } from "@/components/ui/DetailRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import { siteItem } from "@/components/items";
import {
  SITE_MARGIN_KM,
  eventSiteLinksPath,
  isSiteLinkable,
  linkEventToSite,
  siteSuggestionsPath,
  type EventSiteLink,
  type LinkEffect,
  type SiteSuggestion,
} from "@/lib/sites";
import type { EventDetail } from "@/types";
import { LinkFormFields, siteCandidate, type LinkCandidate } from "./LinkDialog";
import { LinkEffectPill } from "./SiteBadges";
import { SatelliteSourcesOffer, fileOffered, useSatelliteOffer } from "./SatelliteSourcesOffer";

/** The site picker's suggestions line: the sites near the event. */
export const NEAR_SITES_COPY = { label: `Sites within ${SITE_MARGIN_KM} km of the event` };

/** The words of a site search, in the dialog and in the forms. */
export const SITE_SEARCH_COPY = {
  label: "Search a site by name",
  placeholder: "Search a site by name",
};

function EventLinkSitePanel({
  event,
  onLinked,
  onDone,
}: {
  event: EventDetail;
  onLinked: () => void;
  onDone: () => void;
}) {
  const [picked, setPicked] = useState<LinkCandidate | null>(null);
  const [effect, setEffect] = useState<LinkEffect | "">("");
  const offer = useSatelliteOffer();
  const suggestions = useApiResource<SiteSuggestion[]>(siteSuggestionsPath(event.coords, ""));

  const link = useMutation(
    async () => {
      await linkEventToSite(event.id, picked!.id, effect as LinkEffect);
      onLinked();
      await fileOffered(picked!.id, event.sources, offer.forEvent(event.id));
    },
    {
      fallback: "The link failed. Try again.",
      onSuccess: onDone,
    },
  );

  return (
    <div className="space-y-3">
      <LinkFormFields
        intro="Pick the site this event happened at, then say what the event shows there. The link holds even when the event lies outside the site's zone."
        pickLabel="Site"
        suggestions={{
          ...NEAR_SITES_COPY,
          rows: suggestions.data?.map(siteCandidate) ?? (suggestions.error ? [] : null),
        }}
        searchLabel={SITE_SEARCH_COPY.label}
        searchPlaceholder={SITE_SEARCH_COPY.placeholder}
        search={(q, signal) =>
          apiFetch<SiteSuggestion[]>(siteSuggestionsPath(event.coords, q), { signal }).then(
            (found) => found.map(siteCandidate),
          )
        }
        picked={picked}
        onPick={setPicked}
        effect={effect}
        onEffectChange={setEffect}
        extra={() => (
          <SatelliteSourcesOffer
            sources={event.sources}
            picked={offer.forEvent(event.id)}
            onToggle={(id) => offer.toggle(event.id, id)}
          />
        )}
      />
      {link.error && <ErrorNotice error={link.error} />}
      <div className="flex justify-end">
        <Button
          action="link"
          variant="primary"
          disabled={!picked || !effect || link.loading}
          onClick={() => void link.run()}
        >
          {link.loading ? "Saving…" : "Link"}
        </Button>
      </div>
    </div>
  );
}

/**
 * The sites of the event page, as two pieces over one read of the event's links:
 *
 * - `block`, the Linked sites block last in the side column: each site the event is linked to, as
 *   a compact `<Item>` with the effect the event shows there as its badge. Null while the event
 *   has no link.
 * - `linkPanel`, a renderer for the owner's in-place **Link site** panel inside the overflow menu.
 *   Null for every other reader.
 *
 * `event` is null while the row loads and on a surface without sites: both fields are null then.
 */
export function useEventSites(event: EventDetail | null): {
  block: ReactNode;
  linkPanel: ((onDone: () => void) => ReactNode) | null;
} {
  const { user } = useAuth();
  const links = useApiResource<EventSiteLink[]>(event ? eventSiteLinksPath(event.id) : null);

  if (!event) return { block: null, linkPanel: null };

  const canLink = user?.id === event.owner.id && isSiteLinkable(event);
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

  const linkPanel = canLink
    ? (onDone: () => void) => (
        <EventLinkSitePanel event={event} onLinked={links.refetch} onDone={onDone} />
      )
    : null;

  return { block, linkPanel };
}
