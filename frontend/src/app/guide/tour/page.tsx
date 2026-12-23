import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { TEXT_LINK } from "@/components/ui/styles";
import { GUIDE_ROUTES } from "@/lib/routes";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in product orientation (gated by `proxy.ts` and `guide/layout.tsx`).
// Section ids (`#layout`, `#visibility`, `#reading-an-event`, `#working-with-others`) are contract.

const TITLE = "How Vidit works";
const DESCRIPTION =
  "Orient yourself on Vidit: the navigation rail, visibility and OPSEC, reading an event page, and peer approvals.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/tour",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTIONS = {
  layout: { title: "The navigation rail" },
  visibility: { title: "Visibility and OPSEC" },
  "reading-an-event": { title: "Reading an event" },
  "working-with-others": { title: "Approvals and co-geolocators" },
} as const;

type SectionId = keyof typeof SECTIONS;

const HEADING = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

function Section({
  id,
  lead,
  children,
}: {
  id: SectionId;
  lead?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card as="section">
      <h2 id={id} className={HEADING}>
        {SECTIONS[id].title}
      </h2>
      {lead && <p className={BODY}>{lead}</p>}
      {children}
    </Card>
  );
}

const COLLABORATION = [
  { title: "Request approval", note: "Ask another analyst to review the current version." },
  {
    title: "Co-geolocators",
    note: "Invite contributors so every byline credits them once accepted.",
  },
];

export default function GuideTourPage() {
  return (
    <PageShell title={TITLE} column="wide" back backFallback={GUIDE_ROUTES.hub}>
      <Section
        id="layout"
        lead="The navigation rail on the left edge opens every surface on Vidit."
      >
        <Shot page="guide" id="layout">
          <p className={NOTE}>
            Use{" "}
            <Link href="/map" className={TEXT_LINK}>
              Map
            </Link>{" "}
            to explore published events and sites with Basemap layers, Filters, and Go to
            coordinates, or use{" "}
            <Link href="/search" className={TEXT_LINK}>
              Search
            </Link>{" "}
            to filter across records. Inline <span className={TERM}>?</span> icons explain every
            control in place.
          </p>
        </Shot>
      </Section>

      <Section
        id="visibility"
        lead="Vidit is a public archive by design. Know what becomes visible before you submit."
      >
        <ul className={LIST}>
          <li>
            <span className={TERM}>Public immediately:</span> published geolocations, sources,
            sites, and cases are public without an account. Imported drafts also appear in the
            public Feed and at their URL while awaiting review, and Assist runs are public as soon
            as they start (with media and context sent to external AI model providers).
          </li>
          <li>
            <span className={TERM}>Preserved files:</span> Vidit strips EXIF metadata from uploaded
            media and stores a SHA-256 hash so files remain verifiable even if the original post
            disappears.
          </li>
          <li>
            <span className={TERM}>Account identity:</span> accounts can be pseudonymous. Linking
            an X or Bluesky handle for bot and archive imports is handled by an administrator and
            shown read-only in Settings.
          </li>
        </ul>
      </Section>

      <Section
        id="reading-an-event"
        lead={
          <>
            Every geolocation page uses the same structure. Read{" "}
            <Link href={GUIDE_ROUTES.methodology} className={TEXT_LINK}>
              Building a proof
            </Link>{" "}
            for how visual matches are constructed.
          </>
        }
      >
        <Shot page="guide" id="event" />
      </Section>

      <Section
        id="working-with-others"
        lead="Peer approvals vouch for the current version of a geolocation."
      >
        <Shot page="guide" id="approvals" />
        <dl className="grid gap-x-8 gap-y-3 border-t border-neutral-800 pt-4 sm:grid-cols-2">
          {COLLABORATION.map(({ title, note }) => (
            <div key={title}>
              <dt className="text-sm font-medium text-neutral-100">{title}</dt>
              <dd className={NOTE}>{note}</dd>
            </div>
          ))}
        </dl>
      </Section>
    </PageShell>
  );
}
