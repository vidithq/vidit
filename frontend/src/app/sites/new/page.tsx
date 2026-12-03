"use client";

import { useId, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { TriangleAlert } from "lucide-react";

import { PUBLISHING_LABEL, usePublishAction } from "@/components/records/PublishActions";
import { RecordShell } from "@/components/records/RecordShell";
import { SectionHeader } from "@/components/records/SectionHeader";
import { SourcesRow } from "@/components/sources/SourcesRow";
import { Callout } from "@/components/ui/Callout";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { PageColumns, PageLoading } from "@/components/ui/PageShell";
import { TEXT_LINK } from "@/components/ui/styles";
import { SiteKindCard, SiteNameField } from "@/components/sites/SiteFormFields";
import { SiteSourceEditor, SiteWriteActions, useSiteSourceDraft } from "@/components/sites/SiteSourceEditor";
import { ZoneEditor, useDrawHistory } from "@/components/sites/ZoneEditor";
import { useMapState } from "@/contexts/MapStateContext";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { cn } from "@/lib/cn";
import { CONTOUR_REQUIREMENT, EMPTY_DRAW, drawReady, zoneFromVertices } from "@/lib/siteZone";
import {
  SITE_KIND_LABELS,
  checkOverlaps,
  createSite,
  siteHref,
  type SiteKind,
  type SiteOverlap,
} from "@/lib/sites";
import { sourceName, sourceWriteError } from "@/lib/sources";

/** Probe for duplicates once the drawing rests. */
const OVERLAP_DEBOUNCE_MS = 500;

function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}

/** The overlap warning: each site whose current zone shares area with the drawn contour, with
 *  both shares. It never blocks, since a position inside a base is a site of its own. */
function OverlapWarning({ overlaps }: { overlaps: SiteOverlap[] }) {
  if (overlaps.length === 0) return null;
  return (
    <Callout role="status" className="space-y-2">
      <p className="flex items-center gap-2 font-medium">
        <TriangleAlert size={15} className="shrink-0" />
        {overlaps.length === 1
          ? "This contour overlaps an existing site"
          : `This contour overlaps ${overlaps.length} existing sites`}
      </p>
      <p className="text-xs">
        Check that it is not the same place. A site inside another one, such as a position
        inside a base, is not a duplicate. The warning does not block the creation.
      </p>
      <ul className="space-y-1.5">
        {overlaps.map((overlap) => (
          <li key={overlap.id} className="flex flex-wrap items-baseline justify-between gap-x-3">
            <span>
              <Link href={siteHref(overlap.id)} target="_blank" className={TEXT_LINK}>
                {overlap.name}
              </Link>{" "}
              <span className="text-xs">{SITE_KIND_LABELS[overlap.kind]}</span>
            </span>
            <span className="text-xs">
              {percent(overlap.share_of_new_zone)} of your contour,{" "}
              {percent(overlap.share_of_existing_zone)} of theirs
            </span>
          </li>
        ))}
      </ul>
    </Callout>
  );
}

/**
 * Creates a site, on the site page's frame: the name typed in the page title like an event form's
 * Title, the write pinned top right, the Sources section with the first source in the main
 * column, then the side column's Location
 * section, the contour drawn on the map, and its Details section, the kind. Below `lg` the side
 * column follows the main column, the site page's order. A contour that shares area with an
 * existing site raises a warning naming both shares. One `POST /sites` writes it all.
 */
export default function NewSitePage() {
  const formId = useId();
  const router = useRouter();
  const { user, loading } = useRequireAuth();
  const { viewState } = useMapState();
  const history = useDrawHistory(EMPTY_DRAW);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<SiteKind | "">("");
  const source = useSiteSourceDraft();
  const [overlaps, setOverlaps] = useState<SiteOverlap[]>([]);
  const [attempt, setAttempt] = useState(0);

  const zone = drawReady(history.state) ? zoneFromVertices(history.state.vertices) : null;
  const zoneKey = zone ? JSON.stringify(zone.coordinates) : "";

  useDebouncedEffect(
    () => {
      if (!zone) {
        setOverlaps([]);
        return;
      }
      const controller = new AbortController();
      checkOverlaps(zone, controller.signal)
        .then(setOverlaps)
        .catch(() => {});
      return () => controller.abort();
    },
    [zoneKey],
    OVERLAP_DEBOUNCE_MS,
  );

  const missing = [
    ...source.missing,
    ...(zone ? [] : [CONTOUR_REQUIREMENT]),
    ...(name.trim() ? [] : ["Name"]),
    ...(kind ? [] : ["Kind"]),
  ];
  const flagged = attempt > 0;

  const create = useMutation(
    () =>
      createSite({
        name: name.trim(),
        kind: kind as SiteKind,
        contour: zone!,
        source: source.payload(),
      }),
    {
      fallback: "The site was not published. Try again.",
      onError: sourceWriteError,
      onSuccess: (site) => router.push(siteHref(site.id)),
    },
  );

  const write = usePublishAction({
    check: () => {
      setAttempt((n) => n + 1);
      if (missing.length > 0) return false;
      create.setError(source.held);
      return source.held === null;
    },
    write: () => void create.run(),
  });

  if (loading || !user) return <PageLoading />;

  return (
    <RecordShell
      title="New site"
      titleField={
        <SiteNameField value={name} onChange={setName} invalid={flagged && !name.trim()} form={formId} />
      }
      backFallback="/map"
      actions={{
        pinned: (
          <SiteWriteActions
            action={write}
            label="Publish site"
            busyLabel={PUBLISHING_LABEL}
            icon="publish"
            missing={missing}
            busy={create.loading}
            error={create.error}
            form={formId}
          />
        ),
        below: <IncompleteFormAnnouncer attempt={attempt} missing={attempt > 0 ? missing : []} />,
      }}
      form={{
        id: formId,
        noValidate: true,
        onSubmit: (e) => {
          e.preventDefault();
          if (!create.loading) write.attempt();
        },
      }}
    >
      <PageColumns
        main={
          <SourcesRow count={1} invalid={flagged && source.missing.length > 0}>
            <SiteSourceEditor state={source} flagged={flagged} name={sourceName(0)} />
          </SourcesRow>
        }
        side={
          <>
            <SectionHeader
              name="location"
              concept="site_location"
              besideScroller
              slot={{
                invalid: flagged && !zone,
                content: (
                  <div className="space-y-3">
                    <ZoneEditor
                      label="Contour"
                      history={history}
                      center={{ lat: viewState.latitude, lng: viewState.longitude, zoom: viewState.zoom }}
                      invalid={flagged && !zone}
                    />
                    <OverlapWarning overlaps={overlaps} />
                  </div>
                ),
              }}
            />
            <SectionHeader
              name="details"
              concept="site_details"
              slot={{
                invalid: flagged && !kind,
                content: <SiteKindCard value={kind} onChange={setKind} invalid={flagged && !kind} />,
              }}
            />
          </>
        }
      />
    </RecordShell>
  );
}
