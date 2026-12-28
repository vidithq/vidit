"use client";

import { useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";

import { CoordinateValue } from "@/components/records/CoordinateActions";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { Tooltip } from "@/components/ui/Tooltip";
import { META_LINE } from "@/components/ui/styles";
import { formatClip, type AssistRunRead } from "@/lib/assist";
import { formatDistance } from "@/lib/format";
import { assistHref } from "@/lib/routes";

const PointMap = dynamic(() => import("@/components/map/PointMap"), { ssr: false });

const IMAGERY_LABELS: Record<string, string> = {
  google_sat: "Google",
  google_tiles: "Google",
  google_hybrid: "Google",
  esri_world: "Esri World",
  esri_clarity: "Esri Clarity",
  esri_wayback: "Esri Wayback",
  arcgis_tiles: "ArcGIS",
  bing_tiles: "Bing",
  osm_tiles: "OSM",
  overpass: "OSM",
  opentopomap_tiles: "OpenTopoMap",
  eox_tiles: "Sentinel-2",
  sentinel_2: "Sentinel-2",
  elevation: "Elevation",
  mapterhorn_tiles: "Elevation",
  mapillary: "Mapillary",
  google_places: "Google Places",
  firms: "NASA FIRMS",
  nominatim: "",
  photon: "",
  google_geocoding: "",
  arcgis_geocoding: "",
  "clarity.maptiles.arcgis.com": "Esri Clarity",
  "wayback.maptiles.arcgis.com": "Esri Wayback",
  "services.arcgisonline.com": "Esri World",
  "server.arcgisonline.com": "Esri World",
  "mt0.google.com": "Google",
  "mt1.google.com": "Google",
  "mt2.google.com": "Google",
  "mt3.google.com": "Google",
  "overpass-api.de": "OSM",
  "tile.openstreetmap.org": "OSM",
  "s3-us-west-2.amazonaws.com": "Elevation",
  "elevation-tiles-prod.s3.amazonaws.com": "Elevation",
  "metadata.maptiles.arcgis.com": "",
};

const STATUS_ORDER: Record<string, number> = {
  lead: 0,
  inconclusive: 1,
  ruled_out: 2,
};

const RULED_OUT_PREVIEW_LIMIT = 3;

function formatImageryLayers(layers: readonly string[] | undefined): string[] {
  if (!layers?.length) return [];
  const out: string[] = [];
  for (const raw of layers) {
    const key = raw.trim().toLowerCase();
    if (!key) continue;
    const mapped = key in IMAGERY_LABELS ? IMAGERY_LABELS[key] : raw.trim();
    if (mapped && !out.includes(mapped)) out.push(mapped);
  }
  return out;
}

interface PlaceEntry {
  lat: number;
  lng: number;
  label: string | null;
  status: "lead" | "inconclusive" | "ruled_out" | null;
  reason: string | null;
}

function collectPlacesChecked(run: AssistRunRead): PlaceEntry[] {
  const summary = run.result_summary;
  const entries: PlaceEntry[] = [];
  const seen = new Set<string>();
  const add = (entry: PlaceEntry) => {
    const key = `${entry.lat.toFixed(5)},${entry.lng.toFixed(5)}`;
    if (seen.has(key)) return;
    seen.add(key);
    entries.push(entry);
  };
  for (const cand of summary?.candidates ?? []) {
    add({
      lat: cand.lat,
      lng: cand.lng,
      label: cand.label ?? null,
      status: cand.status ?? null,
      reason: cand.reason ?? null,
    });
  }
  if (run.outcome === "none") {
    for (const point of summary?.landmarks ?? []) {
      add({
        lat: point.lat,
        lng: point.lng,
        label: point.label ?? null,
        status: null,
        reason: null,
      });
    }
  }
  return entries.sort(
    (a, b) => (STATUS_ORDER[a.status ?? "inconclusive"] ?? 1) - (STATUS_ORDER[b.status ?? "inconclusive"] ?? 1),
  );
}

function statusPillLabel(entry: PlaceEntry, hasUnverifiedLocation: boolean): string {
  if (entry.status === "lead") return "Lead";
  if (entry.status === "inconclusive") return "Inconclusive";
  if (entry.status === "ruled_out") return "Ruled out";
  return hasUnverifiedLocation ? "No proof" : "Considered";
}

export function AssistSearchNotesCard({
  run,
  canRelaunch = false,
}: {
  run: AssistRunRead;
  canRelaunch?: boolean;
}) {
  const [showAllRuledOut, setShowAllRuledOut] = useState(false);
  const summary = run.result_summary ?? null;
  const area = run.mode === "geolocate" && run.outcome === "area" ? summary?.area : null;
  const narrowedFrom =
    area && run.search_area?.kind === "circle" && run.search_area.radius_m > area.radius_m
      ? run.search_area.radius_m
      : null;
  const structured = Boolean(summary?.clues?.length || summary?.blocker);

  const imagery = formatImageryLayers(run.metrics?.imagery_layers);
  const headingDeg = run.metrics?.camera_heading_deg;
  const hasFooter = imagery.length > 0 || (headingDeg !== null && headingDeg !== undefined);

  const places = collectPlacesChecked(run);
  const activePlaces = places.filter((p) => p.status !== "ruled_out");
  const ruledOut = places.filter((p) => p.status === "ruled_out");
  const foldRuledOut = run.mode === "geolocate" && ruledOut.length > RULED_OUT_PREVIEW_LIMIT;
  const visibleRuledOut =
    foldRuledOut && !showAllRuledOut ? ruledOut.slice(0, RULED_OUT_PREVIEW_LIMIT) : ruledOut;
  const hiddenCount = ruledOut.length - visibleRuledOut.length;

  return (
    <>
      <section aria-label="Assist output">
        <SectionEyebrow title="Assist output · Not human-verified" />
        <Card dense className="space-y-3">
          {structured ? (
            <>
              {summary?.text && (
                <p className="text-sm font-medium leading-snug text-neutral-100 [overflow-wrap:anywhere]">
                  {summary.text}
                </p>
              )}

              {!!summary?.clues?.length && (
                <ul className="list-disc space-y-1 pl-4 text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
                  {summary.clues.map((clue, index) => (
                    <li key={index}>{clue}</li>
                  ))}
                </ul>
              )}

              {summary?.blocker && (
                <p className="text-sm leading-relaxed text-neutral-400 [overflow-wrap:anywhere]">
                  <span className="font-medium text-neutral-200">
                    {run.outcome === "multiple_locations" ? "Multiple locations" : "No match"}
                  </span>{" "}
                  · {summary.blocker}
                </p>
              )}
            </>
          ) : (
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
              {summary?.text ||
                (area
                  ? "This area is a starting point for the search. The exact location remains unverified."
                  : run.mode === "prove"
                    ? "Could not confirm a visual match at the target location."
                    : "The available evidence could not narrow the search.")}
            </p>
          )}

          {hasFooter && (
            <p className={`${META_LINE} flex flex-wrap gap-x-3 gap-y-1 text-xs`}>
              {imagery.length > 0 && <span>Imagery: {imagery.join(", ")}</span>}
              {headingDeg !== null && headingDeg !== undefined && (
                <span>Camera bearing: ~{Math.round(headingDeg)}°</span>
              )}
            </p>
          )}

          {area && (
            <div role="region" aria-label="Suggested search area" className="space-y-2 pt-1">
              <div className="h-56 overflow-hidden rounded-lg border border-neutral-800">
                <PointMap
                  point={{ lat: area.lat, lng: area.lng }}
                  radiusM={area.radius_m}
                  pinPreview={false}
                />
              </div>
              <p className="text-xs text-neutral-400">
                Suggested search area · {formatDistance(area.radius_m)} radius
                {narrowedFrom ? ` (narrowed from ${formatDistance(narrowedFrom)})` : ""}
              </p>
            </div>
          )}
        </Card>
      </section>

      {!!summary?.shots?.length && (
        <section aria-label="Identified shots">
          <SectionEyebrow title="Identified shots" />
          <Card dense className="divide-y divide-neutral-800">
            {summary.shots.map((shot, index) => {
              const hasClip =
                shot.start_s !== null &&
                shot.start_s !== undefined &&
                shot.end_s !== null &&
                shot.end_s !== undefined &&
                shot.end_s > shot.start_s;
              const hasMediaIndex =
                shot.media_index !== null &&
                shot.media_index !== undefined &&
                Number.isInteger(shot.media_index) &&
                shot.media_index >= 0;
              const showFilePill = hasMediaIndex && (run.source_media?.length ?? 0) > 1;
              const canOpenShot = canRelaunch && (hasClip || hasMediaIndex);
              const shotActionLabel = hasClip ? "Geolocate clip" : "Geolocate file";
              const shotHref = assistHref({
                mode: "geolocate",
                fromRun: run.id,
                clipStart: hasClip ? (shot.start_s ?? undefined) : undefined,
                clipEnd: hasClip ? (shot.end_s ?? undefined) : undefined,
                mediaIndex: hasMediaIndex ? (shot.media_index ?? undefined) : undefined,
              });
              return (
                <div
                  key={`${shot.media_index ?? "v"}-${shot.start_s ?? "s"}-${index}`}
                  className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                >
                  <div className="flex min-w-0 flex-1 items-start gap-2">
                    {showFilePill && (
                      <Pill tone="neutral" className="shrink-0">
                        {`File ${(shot.media_index ?? 0) + 1}`}
                      </Pill>
                    )}
                    {hasClip && (
                      <Pill tone="neutral" className="shrink-0">
                        {formatClip({ start_s: shot.start_s!, end_s: shot.end_s! })}
                      </Pill>
                    )}
                    <span className="min-w-0 text-sm leading-snug text-neutral-200 [overflow-wrap:anywhere]">
                      {shot.label}
                    </span>
                  </div>
                  {canOpenShot && (
                    <Tooltip label={shotActionLabel}>
                      <Link
                        href={shotHref}
                        aria-label={shotActionLabel}
                        className={buttonClasses("secondary", { icon: true, className: "shrink-0" })}
                      >
                        <ActionIcon action="assist" />
                      </Link>
                    </Tooltip>
                  )}
                </div>
              );
            })}
          </Card>
        </section>
      )}

      {summary?.next_check && (
        <section aria-label="Next step">
          <SectionEyebrow title="Next step" />
          <Card dense>
            <p className="text-sm leading-relaxed text-neutral-300 [overflow-wrap:anywhere]">
              {summary.next_check}
            </p>
          </Card>
        </section>
      )}

      {places.length > 0 && (
        <section aria-label="Places checked">
          <SectionEyebrow title="Places checked" />
          <Card dense className="space-y-4">
            {[...activePlaces, ...visibleRuledOut].map((entry, index) => (
              <div
                key={`${entry.lat}-${entry.lng}-${index}`}
                className="space-y-1 wrap-break-word"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-neutral-200">
                      {entry.label || `Candidate ${index + 1}`}
                    </span>
                    <Pill tone="neutral">{statusPillLabel(entry, run.has_unverified_location)}</Pill>
                  </div>
                  <CoordinateValue lat={entry.lat} lng={entry.lng} compact />
                </div>
                {entry.reason && (
                  <p className="text-sm leading-relaxed text-neutral-400">{entry.reason}</p>
                )}
              </div>
            ))}
            {foldRuledOut && (
              <div>
                <Button
                  variant="ghost"
                  action={showAllRuledOut ? "less" : "more"}
                  onClick={() => setShowAllRuledOut((prev) => !prev)}
                >
                  {showAllRuledOut ? "Show fewer" : `Show ${hiddenCount} more`}
                </Button>
              </div>
            )}
          </Card>
        </section>
      )}
    </>
  );
}
