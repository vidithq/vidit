import type { Metadata } from "next";
import Link from "next/link";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { NumberedSteps, type NumberedStep } from "@/components/ui/NumberedSteps";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { newCaseHref } from "@/lib/cases";
import { GUIDE_ROUTES, NEW_SOURCE_HREF } from "@/lib/routes";
import { NEW_SITE_HREF } from "@/lib/sites";
import { staticPageMetadata } from "../../_og/metadata";

// Signed-in guide explaining how Sources, Events, Sites, and Cases work together (`proxy.ts` and
// `guide/layout.tsx`). Section ids (`#overview`, `#sources`, `#sites`, `#cases`) are contract.

const TITLE = "Sources, Sites, and Cases";
const DESCRIPTION =
  "Understand how Vidit connects Sources, Events, Sites, and Cases: archive reusable footage, track a site's contour across dated satellite imagery, and group geolocations into a shareable case.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/records",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const SUBHEADING = "text-sm font-medium text-neutral-100";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

const SITE_REQUIRED_ITEMS = ["Name", "Kind", "Contour", "Capture date", "A link"];

const SITE_PERMISSIONS = [
  {
    role: "Site owner",
    actions: "Edits the site Name, Kind, and Contour (creating a new version with history).",
  },
  {
    role: "Any signed-in analyst",
    actions:
      "Files newer dated satellite captures on the site. Only the filer can remove a source they filed that has no contour tied to it.",
  },
  {
    role: "Event owner",
    actions: "Links or unlinks their own geolocations to the site with an observed effect.",
  },
] as const;

const CASE_STEPS: NumberedStep[] = [
  {
    title: "Start a Case",
    body: (
      <>
        Open{" "}
        <Link href={newCaseHref()} className={TEXT_LINK}>
          New case
        </Link>
        , click <span className={TERM}>Add to case</span> on an event page, or select rows in{" "}
        <Link href="/search" className={TEXT_LINK}>
          Search
        </Link>{" "}
        after filtering to <span className={TERM}>Events</span> (non-closed, credited to you).
      </>
    ),
  },
  {
    title: "Add events and supporting sources",
    body: "Add any geolocated or draft event credited to you (closed events are ineligible). Events sort chronologically on one coverage map.",
  },
  {
    title: "Share or export",
    body: "Every case has a public page on your profile with OSA JSON and OSA ZIP export.",
  },
];

export default function RecordsGuidePage() {
  return (
    <PageShell title={TITLE} column="wide" back backFallback={GUIDE_ROUTES.hub}>
      <Card as="section">
        <h2 id="overview" className={SECTION}>
          How the four records connect
        </h2>
        <p className={BODY}>
          Most work starts with an <span className={TERM}>Event</span> (a single geolocation). Use{" "}
          <span className={TERM}>Sources</span>, <span className={TERM}>Sites</span>, and{" "}
          <span className={TERM}>Cases</span> to reuse evidence, monitor a place across dates, or
          publish a dossier.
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
      </Card>

      <Card as="section">
        <h2 id="sources" className={SECTION}>
          Sources
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Source</span> stores an archived file, its public URLs, and
          snapshots. Create one under{" "}
          <Link href={NEW_SOURCE_HREF} className={TEXT_LINK}>
            New source
          </Link>{" "}
          to reuse a compilation, report, or satellite capture via{" "}
          <span className={TERM}>Attach existing</span>.
        </p>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Shared ownership:</span> only the owner edits a source; others
            can click <span className={TERM}>Duplicate to my sources</span> without re-uploading.
          </li>
          <li>
            <span className={TERM}>Version safety:</span> each event cites a pinned source version,
            and edits ask which citing events move forward.
          </li>
          <li>
            <span className={TERM}>Duplicate checks:</span> publishing an event with a matching
            source offers one-click <span className={TERM}>Cite this source</span>.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="sites" className={SECTION}>
          Sites
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Site</span> tracks a physical location over time with dated
          satellite imagery. Open{" "}
          <Link href={NEW_SITE_HREF} className={TEXT_LINK}>
            New site
          </Link>{" "}
          to create one; five items are required.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {SITE_REQUIRED_ITEMS.map((item) => (
            <Pill key={item} tone="neutral">
              {item}
            </Pill>
          ))}
        </div>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Timeline and contours:</span> the site page plots the current
            contour over dashed earlier contours alongside dated satellite captures and linked event
            effects. Overlapping contours prompt a confirmation check when publishing.
          </li>
          <li>
            <span className={TERM}>Last-seen honesty:</span> Vidit records when a site was last
            observed on dated imagery; it never claims whether a site is active today.
          </li>
        </ul>
        <h3 className={SUBHEADING}>Who can update a site</h3>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-neutral-800 text-neutral-400">
                <th className="py-2 pr-4 font-medium">Role</th>
                <th className="py-2 font-medium">Allowed actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-800/70">
              {SITE_PERMISSIONS.map(({ role, actions }) => (
                <tr key={role}>
                  <td className="py-2 pr-4 align-top font-medium text-neutral-100 whitespace-nowrap">
                    {role}
                  </td>
                  <td className="py-2 align-top text-neutral-400">{actions}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card as="section">
        <h2 id="cases" className={SECTION}>
          Cases
        </h2>
        <p className={BODY}>
          A <span className={TERM}>Case</span> groups your geolocations and supporting sources into
          one narrative page.
        </p>
        <NumberedSteps steps={CASE_STEPS} />
      </Card>
    </PageShell>
  );
}
