import type { Metadata } from "next";
import Link from "next/link";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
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
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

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
        for raw footage or third-party posts. For your own X or Bluesky posts, use the{" "}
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
        Upload the file, paste its public URLs (never your own geolocation post), and click{" "}
        <span className={TERM}>Archive</span> to save snapshots. Pick{" "}
        <span className={TERM}>Direct</span>, <span className={TERM}>Indirect</span>, or{" "}
        <span className={TERM}>Context</span>, or cite an existing record (see{" "}
        <Link href="/guide/records#sources" className={TEXT_LINK}>
          Sources
        </Link>
        ).
      </>
    ),
  },
  {
    title: "Set the subject coordinates",
    body: (
      <>
        Enter decimal degrees (<span className="font-mono text-neutral-200">48.0159, 37.8024</span>)
        or click the map where the event happened, not where the camera stood. Record a known camera
        vantage under <span className={TERM}>Capture position</span>.
      </>
    ),
  },
  {
    title: "Fill in Details",
    body: (
      <>
        Add a short factual title, set the <span className={TERM}>Occurred</span> date in UTC when
        established, pick the armed conflict, and optionally link a{" "}
        <Link href="/guide/records#sites" className={TEXT_LINK}>
          Site
        </Link>
        .
      </>
    ),
  },
  {
    title: "Attach proof and publish",
    body: (
      <>
        Add your annotated comparison image and brief notes (see{" "}
        <Link href="/methodology" className={TEXT_LINK}>
          Building a proof
        </Link>
        ). Click <span className={TERM}>Publish geolocation</span> twice to confirm version 1.
      </>
    ),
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
          What you need
        </h2>
        <p className={BODY}>
          Publishing creates a public version 1 under your name. Four items are required.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {REQUIRED_ITEMS.map((item) => (
            <Pill key={item} tone="neutral">
              {item}
            </Pill>
          ))}
        </div>
        <p className={NOTE}>
          Turn on <span className={TERM}>Graphic content</span> on any source showing death, injury,
          or human remains so viewers see a blur gate first.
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
        <ul className={LIST}>
          <li>
            <span className={TERM}>Edits create versions:</span> updates publish a new version with
            an optional note while keeping earlier versions readable in History.
          </li>
          <li>
            <span className={TERM}>Closing a mistake:</span> open Edit and close the event with a
            public reason so readers never hit a silent dead link.
          </li>
          <li>
            <span className={TERM}>Collaboration and export:</span> request approvals or invite
            co-geolocators (see{" "}
            <Link href="/guide/tour#working-with-others" className={TEXT_LINK}>
              Working with others
            </Link>
            ), or export as OSA from the Share menu.
          </li>
        </ul>
      </Card>
    </PageShell>
  );
}
