import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import {
  AtSign,
  ClipboardCheck,
  Crosshair,
  Import,
  KeyRound,
  Layers,
  Map,
  Plus,
  Search,
  Settings,
  User,
  Users,
  type LucideIcon,
} from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { NumberedSteps } from "@/components/ui/NumberedSteps";
import { TEXT_LINK } from "@/components/ui/styles";
import { StatusBadge } from "@/components/event/StatusBadge";
import type { EventStatus } from "@/types";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in product tour (gated by `proxy.ts` and `guide/layout.tsx`). Section ids are contract:
// other pages and guides link to `#layout`, `#map-and-search`, `#statuses`, `#bringing-your-work-in`,
// `#working-with-others`, and `#settings`.

const TITLE = "Find your way around Vidit";
const DESCRIPTION =
  "Tour Vidit: the navigation rail, map layers and search filters, reading an event, statuses, bringing your work in, working with other analysts, and your settings.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/tour",
  title: TITLE,
  description: DESCRIPTION,
});

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const SECTIONS = {
  layout: { title: "The layout" },
  "map-and-search": { title: "The map and search" },
  "reading-an-event": { title: "Reading an event" },
  statuses: { title: "The statuses" },
  "bringing-your-work-in": { title: "Bringing your work in" },
  "working-with-others": { title: "Working with others" },
  settings: { title: "Your settings" },
} as const;

type SectionId = keyof typeof SECTIONS;

const HEADING = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const SUBHEADING = "text-sm font-medium text-neutral-100";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const TILE_PAIRS = "grid gap-3 sm:grid-cols-2";

function Section({
  id,
  lead,
  action,
  children,
}: {
  id: SectionId;
  lead?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card as="section">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={id} className={HEADING}>
          {SECTIONS[id].title}
        </h2>
        {action}
      </div>
      {lead && <p className={BODY}>{lead}</p>}
      {children}
    </Card>
  );
}

const MAP_TOOLS = [
  {
    icon: Map,
    title: "Basemaps and overlays",
    note: "Switch styles and toggle roads, buildings, military areas, airports, relief, NASA VIIRS daily imagery, and FIRMS fires.",
  },
  {
    icon: Search,
    title: "Filters and search",
    note: "Filter by conflict, dates, source kind, author, status, or approvals. Select events in Search to open a Case.",
  },
];

const STATUSES: { status: EventStatus; note: ReactNode }[] = [
  { status: "geolocated", note: "Published and vouched for by an analyst." },
  { status: "draft", note: "Imported entry awaiting its owner's review before publishing." },
  { status: "closed", note: "Discarded draft or retracted geolocation with a public reason." },
];

const DETECTION_STEPS = [
  {
    title: "Import creates a draft",
    body: "The draft lands in your Drafts queue on your profile.",
  },
  {
    title: "Review the details",
    body: "Check the coordinates, source, proof, and date.",
  },
  {
    title: "Publish",
    body: "Click Publish geolocation to make it public under your name.",
  },
];

const SUBMIT_PATHS = [
  {
    href: "/import",
    icon: Import,
    title: "Import",
    note: "Bring in X or Bluesky posts, an X archive, an OSA file, or tag @ViditBot.",
  },
  {
    href: "/guide/submit",
    icon: Plus,
    title: "New geolocation",
    note: "Submit raw footage manually from the form.",
  },
  {
    href: "/guide/records",
    icon: Layers,
    title: "New source, site, or case",
    note: "Archive reusable evidence, monitor a place over time, or bundle events.",
  },
  {
    href: "/guide/assist",
    icon: Crosshair,
    title: "Run Assist",
    note: "Investigate a clip or prove candidate coordinates.",
  },
];

const OTHERS = [
  { icon: ClipboardCheck, title: "Request approval", note: "Ask another analyst to review the current version." },
  { icon: Users, title: "Co-geolocators", note: "Invite contributors so every byline credits them once accepted." },
];

const SETTINGS = [
  { icon: User, title: "Profile", note: "Picture, bio, and links on your public portfolio." },
  { icon: AtSign, title: "X and Bluesky handles", note: "Link handles used by social imports and @ViditBot." },
  { icon: KeyRound, title: "API tokens", note: "Create or revoke tokens for external OSA tools." },
  { icon: Settings, title: "Display", note: "Theme, accent color, and inline field help tooltips." },
];

export default function GuideTourPage() {
  return (
    <PageShell title={TITLE} column="wide" back backFallback="/guide">
      <Section id="layout" lead="The navigation rail on the left edge gives access to every surface.">
        <Shot page="guide" id="layout" />
      </Section>

      <Section
        id="map-and-search"
        lead="Published events and tracked sites appear on the map and in Search. Use Go to coordinates in the toolbar to jump to any pair or Google Maps link."
        action={
          <Link href="/map?tour=1" className={buttonClasses("secondary")}>
            <ActionIcon action="play" />
            Interactive map tutorial
          </Link>
        }
      >
        <Shot page="guide" id="map-layers" />
        <div className={TILE_PAIRS}>
          {MAP_TOOLS.map(({ icon, title, note }) => (
            <IconTile key={title} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
      </Section>

      <Section
        id="reading-an-event"
        lead={
          <>
            Every event page follows the same layout. See{" "}
            <Link href="/methodology" className={TEXT_LINK}>
              Building a proof
            </Link>{" "}
            for how visual matches are structured.
          </>
        }
      >
        <Shot page="guide" id="event" />
      </Section>

      <Section id="statuses" lead="Each event carries one status.">
        <dl className="grid items-center gap-x-4 gap-y-3 sm:grid-cols-[auto_1fr]">
          {STATUSES.map(({ status, note }) => (
            <div key={status} className="contents">
              <dt>
                <StatusBadge status={status} />
              </dt>
              <dd className={NOTE}>{note}</dd>
            </div>
          ))}
        </dl>
        <h3 className={SUBHEADING}>From draft to geolocation</h3>
        <NumberedSteps steps={DETECTION_STEPS} />
      </Section>

      <Section
        id="bringing-your-work-in"
        lead={
          <>
            Open{" "}
            <Link href="/submit" className={TEXT_LINK}>
              Submit
            </Link>{" "}
            to import existing work or create a new record.
          </>
        }
      >
        <div className={TILE_PAIRS}>
          {SUBMIT_PATHS.map(({ href, icon, title, note }) => (
            <IconTile key={href} href={href} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
      </Section>

      <Section id="working-with-others">
        <Shot page="guide" id="approvals" />
        <h3 className={SUBHEADING}>Your Feed</h3>
        <Shot page="guide" id="feed" />
        <div className={TILE_PAIRS}>
          {OTHERS.map(({ icon, title, note }) => (
            <IconTile key={title} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
      </Section>

      <Section id="settings" lead="Settings sits at the foot of the rail once you are signed in.">
        <Shot page="guide" id="notifications" />
        <div className={TILE_PAIRS}>
          {SETTINGS.map(({ icon, title, note }) => (
            <IconTile key={title} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
      </Section>
    </PageShell>
  );
}
