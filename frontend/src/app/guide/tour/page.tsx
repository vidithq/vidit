import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import {
  AtSign,
  ClipboardCheck,
  Crosshair,
  FileJson,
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
import { IMPORT_ENTRIES, IMPORT_GLYPH } from "@/components/event-form/importEntries";
import type { EventStatus } from "@/types";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in product tour (gated by `proxy.ts` and `guide/layout.tsx`). Section ids are contract:
// other guides link to `#statuses`, `#map-and-search`, and `#layout`.

const TITLE = "Find your way around Vidit";
const DESCRIPTION =
  "Tour Vidit: the navigation rail, map layers and search filters, how to read an event, statuses, bringing your work in, working with other analysts, and your settings.";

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

const MAP_TOOLS = [
  {
    icon: Map,
    title: "Basemaps and overlays",
    note: "Switch between Auto, Dark, Light, Streets, Terrain, and Satellite 2016. Toggle roads, buildings, military areas and airports, relief, NASA VIIRS daily imagery, and FIRMS fire detections.",
  },
  {
    icon: Search,
    title: "Filters and search",
    note: "Filter the map, feed, or search by conflict, date range, source kind, author, status, or current-version approvals. From /search, select multiple events to open a Case.",
  },
];

const STATUSES: { status: EventStatus; note: ReactNode }[] = [
  { status: "geolocated", note: "An analyst placed it and stands behind it." },
  {
    status: "draft",
    note: "An imported entry awaiting its owner's review before being vouched as Geolocated.",
  },
  { status: "closed", note: "A discarded draft or a retracted geolocation." },
];

const DETECTION_STEPS = [
  { title: "An import puts it on the map and in your Drafts queue, on your profile." },
  { title: "You check the coordinates, the source, the proof and the date." },
  { title: "Only you publish it: Publish makes it a geolocation under your name." },
];

const OTHERS = [
  { icon: ClipboardCheck, title: "Request approval", note: "Ask another analyst to approve your geolocation." },
  { icon: Users, title: "Co-geolocators", note: "Once you accept an owner's invite, every byline credits you." },
];

const SETTINGS = [
  { icon: User, title: "Profile", note: "Your public portfolio: picture, bio and links." },
  { icon: AtSign, title: "X and Bluesky handles", note: "Request the handle links that social imports and the bot use." },
  { icon: KeyRound, title: "API tokens", note: "Create or revoke personal tokens for external OSA tools." },
  { icon: Settings, title: "Display", note: "Light mode, accent color, and field help tooltips." },
];

export default function GuideTourPage() {
  return (
    <PageShell
      title={TITLE}
      back
      backFallback="/guide"
      actions={
        <Link href="/map?tour=1" className={buttonClasses("secondary")}>
          <ActionIcon action="play" />
          Interactive map tutorial
        </Link>
      }
    >
      <Section id="layout" lead="The rail on the left edge of every page holds the places you go.">
        <Shot page="guide" id="layout" />
        <h3 className={SUBHEADING}>On a phone</h3>
        <Shot page="guide" id="layout-phone" narrow />
      </Section>

      <Section
        id="map-and-search"
        lead="Every published event and tracked site sits on the map, readable without signing in."
      >
        <Shot page="guide" id="map-layers" />
        <div className={TILE_PAIRS}>
          {MAP_TOOLS.map(({ icon, title, note }) => (
            <IconTile key={title} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
        <p className={NOTE}>
          Press Go to coordinates in the map toolbar to jump directly to a latitude and longitude
          pair or a Google Maps URL.
        </p>
      </Section>

      <Section
        id="reading-an-event"
        lead={
          <>
            Every event page has the same parts, and the{" "}
            <Link href="/methodology" className={TEXT_LINK}>
              methodology guide
            </Link>{" "}
            shows how to build its proof.
          </>
        }
      >
        <Shot page="guide" id="event" />
      </Section>

      <Section id="statuses" lead="Every event carries one status, so you know what you are reading.">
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
            The{" "}
            <Link href="/import#detection" className={TEXT_LINK}>
              import guide
            </Link>{" "}
            explains social and OSA imports, and the{" "}
            <Link href="/guide/submit" className={TEXT_LINK}>
              submit guide
            </Link>{" "}
            walks through publishing manually.
          </>
        }
      >
        <div className={TILE_PAIRS}>
          {IMPORT_ENTRIES.map(({ anchor, title, when }) => (
            <IconTile
              key={anchor}
              href={`/import#${anchor}`}
              icon={IMPORT_GLYPH[anchor]}
              title={title}
              note={when}
            />
          ))}
          <IconTile
            href="/import#osa"
            icon={glyph(FileJson)}
            title="Import an OSA file"
            note="Bring in a .osa.zip or .osa.json from Azimut or another tool."
          />
          <IconTile
            href="/guide/submit"
            icon={glyph(Plus)}
            title="Publish a geolocation manually"
            note="Walk through the form from footage to version 1."
          />
          <IconTile
            href="/guide/assist"
            icon={glyph(Crosshair)}
            title="Run Assist on footage"
            note="Investigate a clip or prove candidate coordinates."
          />
        </div>
        <p className={NOTE}>
          Need to archive reusable sources, track a site over time, or assemble a case? Read{" "}
          <Link href="/guide/records" className={TEXT_LINK}>
            Sources, Sites, and Cases
          </Link>
          .
        </p>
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
        <p className={NOTE}>
          Turn field help tooltips off in Display once you know the forms, or leave them on to read
          inline definitions anywhere in the app.
        </p>
      </Section>

      <Card as="section">
        <div className="flex items-center gap-2 text-sm text-neutral-300">
          <Layers size={14} className="text-neutral-400 shrink-0" />
          <span>
            Ready to publish? Continue with{" "}
            <Link href="/guide/submit" className={TEXT_LINK}>
              Publish your first geolocation
            </Link>
            .
          </span>
        </div>
      </Card>
    </PageShell>
  );
}
