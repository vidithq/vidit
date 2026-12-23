"use client";

import Link from "next/link";
import { Bot, Crosshair, Import, Layers, type LucideIcon } from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { STEP_NUMBER } from "@/components/ui/NumberedSteps";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { GUIDE_ROUTES, submitHref } from "@/lib/routes";

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const START_HERE = [
  {
    step: 1,
    href: GUIDE_ROUTES.tour,
    title: "How Vidit works",
    note: "Navigation rail, visibility and OPSEC, event pages, and peer approvals.",
  },
  {
    step: 2,
    href: GUIDE_ROUTES.methodology,
    title: "Build a proof",
    note: "Verify sources and match fixed visual anchors against satellite imagery.",
  },
  {
    step: 3,
    href: GUIDE_ROUTES.submit,
    title: "Publish and review drafts",
    note: "Required fields, archive snapshots, the Drafts queue, and event statuses.",
  },
] as const;

const WORKFLOWS = [
  {
    href: GUIDE_ROUTES.import,
    icon: Import,
    title: "Import existing work",
    note: "Upload an X archive, paste an X or Bluesky post, or import an OSA file.",
    requiresAssist: false,
  },
  {
    href: GUIDE_ROUTES.bot,
    icon: Bot,
    title: "Use @ViditBot on X",
    note: "Tag the bot under a post on X to save a draft or start an Assist run.",
    requiresAssist: false,
  },
  {
    href: GUIDE_ROUTES.assist,
    icon: Crosshair,
    title: "Run Assist on footage",
    note: "Import a post link to investigate footage or test candidate coordinates.",
    requiresAssist: true,
  },
  {
    href: GUIDE_ROUTES.records,
    icon: Layers,
    title: "Sources, Sites, and Cases",
    note: "Reuse evidence across events, track a site over time, or assemble a case.",
    requiresAssist: false,
  },
] as const;

const INTERACTIVE_TOURS = [
  { href: `${submitHref("single")}&tour=1`, label: "Submit a geolocation", requiresAssist: false },
  { href: "/assist?tour=1", label: "Assist", requiresAssist: true },
] as const;

export function GuideHubContent() {
  const { enabled: assistEnabled } = useAssistConfig();
  const visibleWorkflows = WORKFLOWS.filter((item) => !item.requiresAssist || assistEnabled);
  const visibleTours = INTERACTIVE_TOURS.filter((item) => !item.requiresAssist || assistEnabled);

  return (
    <>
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
        <SectionEyebrow title="Workflows" margin="none" />
        <div className="grid gap-3 sm:grid-cols-2">
          {visibleWorkflows.map(({ href, icon, title, note }) => (
            <IconTile
              key={href}
              href={href}
              icon={glyph(icon)}
              title={title}
              note={note}
            />
          ))}
        </div>
      </Card>

      <Card as="section">
        <SectionEyebrow title="Interactive tutorials" margin="none" />
        <p className="text-[13px] leading-relaxed text-neutral-400">
          Launch a guided overlay directly inside the workspace. You can dismiss it at any time
          with Escape or reopen it from here.
        </p>
        <div className="flex flex-wrap gap-2">
          {visibleTours.map(({ href, label }) => (
            <Link key={href} href={href} className={buttonClasses("secondary")}>
              <ActionIcon action="play" />
              {label}
            </Link>
          ))}
        </div>
      </Card>
    </>
  );
}
