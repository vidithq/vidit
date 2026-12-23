import type { Metadata } from "next";
import Link from "next/link";
import { FolderOpen, Link2, MapPin, MapPinPlus, type LucideIcon } from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { NumberedSteps, type NumberedStep } from "@/components/ui/NumberedSteps";
import { TEXT_LINK } from "@/components/ui/styles";
import { newCaseHref } from "@/lib/cases";
import { NEW_SOURCE_HREF, submitHref } from "@/lib/routes";
import { NEW_SITE_HREF } from "@/lib/sites";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in guide explaining how Sources, Events, Sites, and Cases work together (`proxy.ts` and
// `guide/layout.tsx`). Section ids (`#sources`, `#sites`, `#cases`) are stable anchors linked from
// forms and other guides.

const TITLE = "Sources, Sites, and Cases";
const DESCRIPTION =
  "Understand how Vidit connects Sources, Events, Sites, and Cases: archive reusable footage, track a site's contour across dated satellite imagery, and group geolocations into a shareable case.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/records",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const SITE_STEPS: NumberedStep[] = [
  {
    title: "Name the place and pick its kind",
    body: "Open Submit and choose Site. Give the place a short factual name and select its kind (such as a base, depot, or airfield). Only the site owner changes the name or kind, and earlier names stay in History.",
  },
  {
    title: "File the first dated satellite source",
    body: "Attach the satellite capture date (UTC) and a full provider permalink that reopens the same image at that date. Add a plain note describing what the image shows without speculating.",
  },
  {
    title: "Draw the contour on the map",
    body: "Trace the site's boundary over the imagery. Vidit warns you if the polygon overlaps an existing site so analysts avoid duplicates. Every earlier contour stays dashed and readable in History.",
  },
  {
    title: "Update over time and link events",
    body: "Any analyst can file newer dated satellite captures on the site. Event owners link published geolocations to the site with an effect (damage, destruction, activity, or other), even when an event lies outside the contour.",
  },
];

const CASE_STEPS: NumberedStep[] = [
  {
    title: "Start a Case from three places",
    body: (
      <>
        Open{" "}
        <Link href={newCaseHref()} className={TEXT_LINK}>
          New case
        </Link>
        , click <span className={TERM}>Add to case</span> on any of your event pages, or select
        multiple rows on{" "}
        <Link href="/search" className={TEXT_LINK}>
          Search
        </Link>{" "}
        to create a case in bulk.
      </>
    ),
  },
  {
    title: "Add title, description, events, and sources",
    body: "Group your published geolocations and drafts alongside any collected sources that provide context. Events sort by date and appear together on one coverage map.",
  },
  {
    title: "Share or export the whole set",
    body: "Every case has a public page on your profile. Use Share to copy the link or export all included events as an OSA JSON or OSA ZIP package.",
  },
];

export default function RecordsGuidePage() {
  return (
    <PageShell
      title={TITLE}
      back
      backFallback="/guide"
      actions={
        <Link href={`${NEW_SITE_HREF}?tour=1`} className={buttonClasses("secondary")}>
          <ActionIcon action="play" />
          Interactive site tutorial
        </Link>
      }
    >
      <Card as="section">
        <h2 id="overview" className={SECTION}>
          How the four records connect
        </h2>
        <p className={BODY}>
          Most work starts with a single geolocation (an <span className={TERM}>Event</span>). Use{" "}
          <span className={TERM}>Sources</span>, <span className={TERM}>Sites</span>, and{" "}
          <span className={TERM}>Cases</span> when evidence spans multiple events, when you monitor a
          place across satellite dates, or when you want to publish a dossier.
        </p>

        <figure className="space-y-2">
          <div className="w-full overflow-x-auto rounded-lg border border-neutral-800 bg-neutral-950 p-4">
            <svg
              viewBox="0 0 720 190"
              className="h-auto w-full min-w-[520px] text-neutral-400"
              role="img"
              aria-label="Diagram showing how Sources feed Events, and how Events link to Sites and Cases"
            >
              <defs>
                <marker
                  id="records-arrow"
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 1 L 10 5 L 0 9 z" fill="currentColor" />
                </marker>
              </defs>

              <rect
                x="12"
                y="54"
                width="150"
                height="82"
                rx="8"
                className="fill-neutral-900 stroke-neutral-700"
                strokeWidth="1.5"
              />
              <text x="26" y="80" className="fill-orange-400" fontSize="12" fontWeight="600">
                Source
              </text>
              <text x="26" y="100" className="fill-neutral-400" fontSize="12">
                Archived media
              </text>
              <text x="26" y="118" className="fill-neutral-400" fontSize="12">
                and post URLs
              </text>

              <rect
                x="222"
                y="54"
                width="162"
                height="82"
                rx="8"
                className="fill-neutral-900 stroke-orange-500"
                strokeWidth="1.8"
              />
              <text x="236" y="80" className="fill-neutral-100" fontSize="12" fontWeight="600">
                Event (Geolocation)
              </text>
              <text x="236" y="100" className="fill-neutral-400" fontSize="12">
                Coordinates, date,
              </text>
              <text x="236" y="118" className="fill-neutral-400" fontSize="12">
                conflict, and proof
              </text>

              <rect
                x="472"
                y="14"
                width="234"
                height="70"
                rx="8"
                className="fill-neutral-900 stroke-neutral-700"
                strokeWidth="1.5"
              />
              <text x="486" y="40" className="fill-orange-400" fontSize="12" fontWeight="600">
                Site
              </text>
              <text x="486" y="60" className="fill-neutral-400" fontSize="12">
                Contours + dated satellite sources
              </text>

              <rect
                x="472"
                y="106"
                width="234"
                height="70"
                rx="8"
                className="fill-neutral-900 stroke-neutral-700"
                strokeWidth="1.5"
              />
              <text x="486" y="132" className="fill-orange-400" fontSize="12" fontWeight="600">
                Case
              </text>
              <text x="486" y="152" className="fill-neutral-400" fontSize="12">
                Curated set of events and sources
              </text>

              <line
                x1="162"
                y1="95"
                x2="218"
                y2="95"
                stroke="currentColor"
                strokeWidth="1.5"
                markerEnd="url(#records-arrow)"
              />
              <text x="174" y="86" className="fill-neutral-400" fontSize="12">
                cites
              </text>

              <path
                d="M 384 82 C 422 82, 428 49, 468 49"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                markerEnd="url(#records-arrow)"
              />
              <text x="394" y="44" className="fill-neutral-400" fontSize="12">
                effect at
              </text>

              <path
                d="M 384 108 C 422 108, 428 141, 468 141"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                markerEnd="url(#records-arrow)"
              />
              <text x="392" y="156" className="fill-neutral-400" fontSize="12">
                grouped in
              </text>
            </svg>
          </div>
          <figcaption className={NOTE}>
            One source can be cited by many events and cases. One event can link to sites and belong
            to cases.
          </figcaption>
        </figure>

        <div className="grid gap-3 sm:grid-cols-2">
          <IconTile
            href={submitHref("single")}
            icon={glyph(MapPin)}
            title="New geolocation"
            note="Record one dated event with coordinates and visual proof."
          />
          <IconTile
            href={NEW_SOURCE_HREF}
            icon={glyph(Link2)}
            title="New source"
            note="Archive footage, imagery, or a report link for reuse across records."
          />
          <IconTile
            href={NEW_SITE_HREF}
            icon={glyph(MapPinPlus)}
            title="New site"
            note="Monitor a physical location with dated satellite sources and contours."
          />
          <IconTile
            href={newCaseHref()}
            icon={glyph(FolderOpen)}
            title="New case"
            note="Bundle events and sources into one shareable investigation."
          />
        </div>
      </Card>

      <Card as="section">
        <h2 id="sources" className={SECTION}>
          Sources
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Source</span> is a piece of evidence: an uploaded file, the URLs
          where it appeared, archived snapshots, and capture metadata. Creating a standalone source
          under{" "}
          <Link href={NEW_SOURCE_HREF} className={TEXT_LINK}>
            New source
          </Link>{" "}
          lets you archive a compilation video, report, or satellite capture once and reuse it on
          several geolocations or cases via <span className={TERM}>Attach existing</span>.
        </p>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Shared ownership:</span> only a source&apos;s owner edits it. To
            cite another analyst&apos;s source with your own changes, click{" "}
            <span className={TERM}>Duplicate to my sources</span>; Vidit reuses the stored media
            file without re-uploading.
          </li>
          <li>
            <span className={TERM}>Version safety:</span> every event cites a specific version of a
            source. When an owner edits a shared source, they choose which citing events move to the
            new version with a version note.
          </li>
          <li>
            <span className={TERM}>Duplicate checks:</span> when you publish an event with a new
            source that matches one already on Vidit, the confirmation dialog offers one-click{" "}
            <span className={TERM}>Cite this source</span>.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="sites" className={SECTION}>
          Sites
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Site</span> tracks a physical place over time rather than a
          single moment. Sites appear on the map alongside events and carry their own dated
          satellite history.
        </p>
        <Shot page="records" id="site-new" />
        <NumberedSteps steps={SITE_STEPS} />
        <p className={NOTE}>
          Vidit reports when a site was last seen in a dated satellite capture; it never claims
          whether a site is active today.
        </p>
      </Card>

      <Card as="section">
        <h2 id="cases" className={SECTION}>
          Cases
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Case</span> collects your geolocations and supporting sources
          into one narrative page, such as an operation, a rail corridor, or a sequence of strikes.
        </p>
        <NumberedSteps steps={CASE_STEPS} />
      </Card>
    </PageShell>
  );
}
