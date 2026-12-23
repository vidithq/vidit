import type { Metadata } from "next";
import Link from "next/link";
import {
  ClipboardCheck,
  FileCheck2,
  GitBranch,
  MapPin,
  ShieldCheck,
  Users,
  type LucideIcon,
} from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { NumberedSteps, type NumberedStep } from "@/components/ui/NumberedSteps";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { submitHref } from "@/lib/routes";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in step-by-step walkthrough for manual geolocation submission (`proxy.ts` and `guide/layout.tsx`).

const TITLE = "Publish your first geolocation";
const DESCRIPTION =
  "Step-by-step guide to submitting a geolocation on Vidit: add and archive sources, enter subject coordinates, fill in conflict and date details, attach visual proof, and publish version 1.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/submit",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const TERM = "text-neutral-100";

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const REQUIRED_ITEMS = [
  "Source file (direct or indirect)",
  "Subject coordinates",
  "Armed conflict",
  "Visual proof",
];

const STEPS: NumberedStep[] = [
  {
    title: "Open Submit and pick Geolocation",
    body: (
      <>
        Open{" "}
        <Link href={submitHref("single")} className={TEXT_LINK}>
          Submit
        </Link>{" "}
        and choose <span className={TERM}>Geolocation</span>. Use this form when you are starting
        from raw footage or a third party&apos;s post. If you already posted the geolocation on X or
        Bluesky, use the{" "}
        <Link href="/import" className={TEXT_LINK}>
          import guide
        </Link>{" "}
        instead.
      </>
    ),
  },
  {
    title: "Add and archive the source",
    body: (
      <>
        Upload the original photo or video and paste every public URL where it was posted, never
        your own geolocation post. Click <span className={TERM}>Archive</span> beside each link to
        attach a Wayback Machine, archive.today, or Ghostarchive copy so the evidence survives if
        the post disappears. Vidit copies uploaded files to its own storage immediately, strips
        image EXIF metadata, and records a SHA-256 fingerprint. Pick a role:{" "}
        <span className={TERM}>Direct</span> (the act as it happens),{" "}
        <span className={TERM}>Indirect</span> (aftermath such as smoke or damage), or{" "}
        <span className={TERM}>Context</span> (earlier imagery or supporting reports).
      </>
    ),
  },
  {
    title: "Place the subject coordinates",
    body: (
      <>
        Enter decimal degrees (latitude then longitude, for example{" "}
        <span className="font-mono text-neutral-200">48.0159, 37.8024</span>) or click the map.
        Place the pin on the ground location the footage shows, not where the camera stood. If the
        camera vantage point is known and differs from the subject, record it in the optional{" "}
        <span className={TERM}>Capture position</span> field on the source.
      </>
    ),
  },
  {
    title: "Fill in Details",
    body: (
      <>
        Write a short, factual title naming what happened and where. Set the{" "}
        <span className={TERM}>Occurred</span> date (and time of day in UTC if known) to when the
        event happened, not when it was posted; leave the date blank when the footage does not
        establish it. Select the armed conflict, add searchable tags, and optionally link a{" "}
        <Link href="/guide/records#sites" className={TEXT_LINK}>
          Site
        </Link>{" "}
        with the effect shown.
      </>
    ),
  },
  {
    title: "Attach your proof and publish",
    body: (
      <>
        Add your annotated comparison image and a short explanation showing how the footage matches
        satellite imagery; see{" "}
        <Link href="/methodology" className={TEXT_LINK}>
          Building a proof
        </Link>
        . If a matching source already exists on Vidit, the publish dialog offers to cite it instead
        of duplicating it. Click <span className={TERM}>Publish geolocation</span> twice to confirm
        version 1.
      </>
    ),
  },
];

const AFTER_PUBLISH = [
  {
    icon: GitBranch,
    title: "Versioned edits",
    note: "Every edit publishes a new version with an optional note while keeping every earlier version readable in History.",
  },
  {
    icon: ClipboardCheck,
    title: "Approvals",
    note: "Request an approval from another analyst on the event page. Approvals cover the current version only.",
  },
  {
    icon: Users,
    title: "Co-geolocators",
    note: "Invite analysts who worked with you. Once they accept, every byline credits them alongside you.",
  },
  {
    icon: FileCheck2,
    title: "Share and OSA export",
    note: "Use Share on the event page to copy a stable link or export the record as OSA JSON or an OSA ZIP package.",
  },
];

export default function SubmitGuidePage() {
  return (
    <PageShell
      title={TITLE}
      back
      backFallback="/guide"
      actions={
        <Link href={`${submitHref("single")}&tour=1`} className={buttonClasses("secondary")}>
          <ActionIcon action="play" />
          Interactive tutorial
        </Link>
      }
    >
      <Card as="section">
        <h2 id="prepare" className={SECTION}>
          What you need before publishing
        </h2>
        <p className={BODY}>
          Publishing a geolocation makes the event public under your name at version 1. Every
          published geolocation requires four pieces of evidence.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {REQUIRED_ITEMS.map((item) => (
            <Pill key={item} tone="neutral">
              {item}
            </Pill>
          ))}
        </div>
        <p className={NOTE}>
          If the footage shows death, injury, or human remains, turn on{" "}
          <span className={TERM}>Graphic content</span> on that source before publishing so viewers
          see a blur gate first.
        </p>
      </Card>

      <Card as="section">
        <h2 id="steps" className={SECTION}>
          Step by step
        </h2>
        <Shot page="submit" id="form" />
        <NumberedSteps steps={STEPS} />
      </Card>

      <Card as="section">
        <h2 id="after-publish" className={SECTION}>
          After publishing
        </h2>
        <div className="grid gap-3 sm:grid-cols-2">
          {AFTER_PUBLISH.map(({ icon, title, note }) => (
            <IconTile key={title} icon={glyph(icon)} title={title} note={note} />
          ))}
        </div>
        <p className={NOTE}>
          If a geolocation turns out to be wrong, open Edit and close it with a public reason. The
          page stays readable with the Closed status and your explanation so readers never hit a
          silent dead link.
        </p>
      </Card>

      <Card as="section">
        <div className="grid gap-3 sm:grid-cols-2">
          <IconTile
            href="/methodology"
            icon={glyph(ShieldCheck)}
            title="Building a proof"
            note="How to pin visual anchors, link satellite permalinks, and check shadow direction."
          />
          <IconTile
            href="/guide/records"
            icon={glyph(MapPin)}
            title="Sources, Sites, and Cases"
            note="Reuse sources across events, track sites over time, and group events into cases."
          />
        </div>
      </Card>
    </PageShell>
  );
}
