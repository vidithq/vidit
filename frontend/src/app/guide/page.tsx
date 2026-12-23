import type { Metadata } from "next";
import Link from "next/link";
import { Bot, Crosshair, Import, Layers, type LucideIcon } from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { STEP_NUMBER } from "@/components/ui/NumberedSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { submitHref } from "@/lib/routes";
import { NEW_SITE_HREF } from "@/lib/sites";
import { staticPageMetadata } from "../_og/metadata";

// Signed-in Guides hub (gated by `proxy.ts` and `guide/layout.tsx`), linked from the rail, the
// registration email, and the post-registration screen. Each guide appears once across Start here
// and More workflows.

const TITLE = "Guides";
const DESCRIPTION =
  "Learn how to use Vidit: tour the interface, publish your first geolocation, build a proof, import from X, Bluesky or OSA, run Assist, and organize Sources, Sites and Cases.";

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
    title: "Tour Vidit",
    note: "Layout, map layers, event pages, statuses, and settings.",
  },
  {
    step: 2,
    href: "/guide/submit",
    title: "Publish a geolocation",
    note: "Checklist from raw footage and archived links to version 1.",
  },
  {
    step: 3,
    href: "/methodology",
    title: "Build a proof",
    note: "Match fixed visual anchors between footage and satellite imagery.",
  },
] as const;

const WORKFLOWS = [
  {
    href: "/import",
    icon: Import,
    title: "Import existing work",
    note: "Bring in posts from X or Bluesky, upload an X archive, or import OSA files.",
    needs: ["Linked handle or OSA file"],
  },
  {
    href: "/bot",
    icon: Bot,
    title: "Use @ViditBot on X",
    note: "Tag the bot under a post on X to save a draft or start an Assist run.",
    needs: ["Linked X handle"],
  },
  {
    href: "/guide/assist",
    icon: Crosshair,
    title: "Run Assist on footage",
    note: "Investigate a clip or prove candidate coordinates from /assist.",
    needs: ["Photo or video", "Optional area hint"],
  },
  {
    href: "/guide/records",
    icon: Layers,
    title: "Sources, Sites, and Cases",
    note: "Reuse evidence across events, track a site over time, or assemble a case.",
    needs: ["Links", "Dated imagery", "Events"],
  },
] as const;

const INTERACTIVE_TOURS = [
  { href: "/map?tour=1", label: "Map" },
  { href: `${submitHref("single")}&tour=1`, label: "Geolocation form" },
  { href: "/assist?tour=1", label: "Assist" },
  { href: `${NEW_SITE_HREF}?tour=1`, label: "New site" },
] as const;

export default function GuideHubPage() {
  return (
    <PageShell
      title={TITLE}
      subtitle="Short guides and interactive walkthroughs for Vidit. Every form field also has a ? help tooltip."
    >
      <Card as="section">
        <SectionEyebrow title="Start here" margin="none" />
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
        <SectionEyebrow title="More workflows" margin="none" />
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
        <SectionEyebrow title="Interactive tutorials" margin="none" />
        <p className="text-[13px] leading-relaxed text-neutral-400">
          Walk through the interface step by step inside the app.
        </p>
        <div className="flex flex-wrap gap-2">
          {INTERACTIVE_TOURS.map(({ href, label }) => (
            <Link key={href} href={href} className={buttonClasses("secondary")}>
              <ActionIcon action="play" />
              {label}
            </Link>
          ))}
        </div>
      </Card>
    </PageShell>
  );
}
