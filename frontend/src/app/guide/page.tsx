import type { Metadata } from "next";
import {
  BookOpen,
  Bot,
  Compass,
  Crosshair,
  Import,
  Layers,
  MapPin,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { LinkRow } from "@/components/ui/LinkRow";
import { STEP_NUMBER } from "@/components/ui/NumberedSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { staticPageMetadata } from "../_og/metadata";

// Public Guides hub (see `PUBLIC_PREFIXES` in `proxy.ts`), linked from the rail, the landing
// page, the registration email and the post-registration screen.

const TITLE = "Guides";
const DESCRIPTION =
  "Learn how to use Vidit: tour the map and event pages, publish your first geolocation, build a proof, import from X, Bluesky or OSA, run Assist, and organize Sources, Sites and Cases.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide",
  title: TITLE,
  description: DESCRIPTION,
});

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const START_HERE = [
  {
    step: 1,
    href: "/guide/tour",
    title: "Find your way around Vidit",
    note: "Learn the rail, map layers, event pages, statuses, approvals, and settings.",
  },
  {
    step: 2,
    href: "/guide/submit",
    title: "Publish your first geolocation",
    note: "Walk through a submission from raw footage and archived links to version 1.",
  },
  {
    step: 3,
    href: "/methodology",
    title: "Build an auditable proof",
    note: "Match fixed visual anchors between footage and satellite imagery.",
  },
] as const;

const WORKFLOWS = [
  {
    href: "/guide/submit",
    icon: MapPin,
    title: "Publish a geolocation manually",
    note: "Start from footage on your device or a public URL and fill in the form.",
    needs: ["Source file or link", "Coordinates", "Proof"],
  },
  {
    href: "/import",
    icon: Import,
    title: "Import from X, Bluesky, or OSA",
    note: "Bring existing geolocations in as drafts via post links, archives, bots, or OSA files.",
    needs: ["Linked handle or OSA file"],
  },
  {
    href: "/guide/assist",
    icon: Crosshair,
    title: "Run Assist on footage",
    note: "Start a geolocation or proof run from /assist or @ViditBot and review the output.",
    needs: ["Video or photo", "Optional area hint"],
  },
  {
    href: "/guide/records",
    icon: Layers,
    title: "Organize Sources, Sites, and Cases",
    note: "Archive reusable sources, track a site contour across satellite dates, or share a case.",
    needs: ["Links", "Dated imagery", "Published events"],
  },
] as const;

const ALL_GUIDES: {
  icon: LucideIcon;
  label: string;
  value: string;
  href: string;
}[] = [
  {
    icon: Compass,
    label: "Tour",
    value: "Find your way around Vidit",
    href: "/guide/tour",
  },
  {
    icon: MapPin,
    label: "Submit",
    value: "Publish your first geolocation",
    href: "/guide/submit",
  },
  {
    icon: ShieldCheck,
    label: "Methodology",
    value: "Building a proof",
    href: "/methodology",
  },
  {
    icon: Import,
    label: "Import",
    value: "Import your work from X, Bluesky, and OSA",
    href: "/import",
  },
  {
    icon: Bot,
    label: "Bot",
    value: "Use @ViditBot on X",
    href: "/bot",
  },
  {
    icon: Crosshair,
    label: "Assist",
    value: "Run Assist on footage",
    href: "/guide/assist",
  },
  {
    icon: Layers,
    label: "Records",
    value: "Sources, Sites, and Cases",
    href: "/guide/records",
  },
];

export default function GuideHubPage() {
  return (
    <PageShell
      title={TITLE}
      subtitle="Learn how Vidit works, from your first geolocation to imports, Assist runs, Sites, and Cases. Every form field also carries a ? tooltip."
    >
      <Card as="section">
        <SectionEyebrow title="Start here" margin="none" />
        <p className="text-sm text-neutral-300 leading-relaxed">
          New to Vidit? Follow these three guides in order to learn the layout, publish one
          geolocation, and build a proof another analyst can audit.
        </p>
        <div className="grid gap-3 sm:grid-cols-3">
          {START_HERE.map(({ step, href, title, note }) => (
            <IconTile
              key={href}
              href={href}
              icon={<span className={STEP_NUMBER}>{step}</span>}
              title={title}
              note={note}
            />
          ))}
        </div>
      </Card>

      <Card as="section">
        <SectionEyebrow title="Choose by workflow" margin="none" />
        <div className="grid gap-3 sm:grid-cols-2">
          {WORKFLOWS.map(({ href, icon, title, note, needs }) => (
            <IconTile
              key={href}
              href={href}
              icon={glyph(icon)}
              title={title}
              note={note}
              needs={[...needs]}
            />
          ))}
        </div>
      </Card>

      <Card as="section">
        <div className="flex items-center gap-2">
          <BookOpen size={14} className="text-neutral-400" />
          <SectionEyebrow variant="heading" title="All guides" />
        </div>
        <div className="space-y-2">
          {ALL_GUIDES.map(({ icon, label, value, href }) => (
            <LinkRow
              key={href}
              icon={icon}
              label={label}
              value={value}
              href={href}
              external={false}
            />
          ))}
        </div>
      </Card>
    </PageShell>
  );
}
