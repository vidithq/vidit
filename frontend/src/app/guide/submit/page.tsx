import type { Metadata } from "next";
import Link from "next/link";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { NumberedSteps } from "@/components/ui/NumberedSteps";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { StatusBadge } from "@/components/event/StatusBadge";
import { GUIDE_ROUTES, submitHref } from "@/lib/routes";
import type { EventStatus } from "@/types";
import { staticPageMetadata } from "../../_og/metadata";

// Signed-in guide for publishing a geolocation and reviewing drafts (`proxy.ts` and
// `guide/layout.tsx`). Section ids (`#prepare`, `#statuses`, `#after-publish`) are contract.

const TITLE = "Publish and review drafts";
const DESCRIPTION =
  "Required fields, source archiving, event statuses, the Drafts review queue, and versioning after publishing on Vidit.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/submit",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const SUBHEADING = "text-sm font-medium text-neutral-100";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

const REQUIRED_ITEMS = [
  "Title",
  "Source file",
  "Source URL",
  "Coordinates",
  "Conflict",
  "Proof",
];

const STATUSES: { status: EventStatus; note: string }[] = [
  { status: "geolocated", note: "Published and vouched for by an analyst." },
  {
    status: "draft",
    note: "Imported entry awaiting its owner's review before publishing. Drafts stay visible on the Feed and at their URL.",
  },
  { status: "closed", note: "Discarded draft or retracted geolocation with a public reason." },
];

const DRAFT_STEPS = [
  {
    title: "Import creates a draft",
    body: "Drafts from X, Bluesky, Assist, or OSA imports land in the Drafts queue on your profile, split into Ready and Incomplete.",
  },
  {
    title: "Review and complete missing fields",
    body: "Verify coordinates, source URL and role, capture details, conflict, event date, and proof images.",
  },
  {
    title: "Publish or discard",
    body: "Click Publish geolocation to make it version 1 under your name, or close the draft if it should not be published.",
  },
];

export default function SubmitGuidePage() {
  return (
    <PageShell
      title={TITLE}
      column="wide"
      back
      backFallback={GUIDE_ROUTES.hub}
      actions={
        <Link href={`${submitHref("single")}&tour=1`} className={buttonClasses("secondary")}>
          <ActionIcon action="play" />
          Interactive tutorial
        </Link>
      }
    >
      <Card as="section">
        <h2 id="prepare" className={SECTION}>
          What you need to publish
        </h2>
        <p className={BODY}>
          Open{" "}
          <Link href={submitHref("single")} className={TEXT_LINK}>
            Submit
          </Link>{" "}
          and choose <span className={TERM}>Geolocation</span> to publish a public version 1 under
          your name. Six items are required on a fresh form.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {REQUIRED_ITEMS.map((item) => (
            <Pill key={item} tone="neutral">
              {item}
            </Pill>
          ))}
        </div>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Sources and archiving:</span> upload raw footage or attach an
            existing source, add its public URLs (never your own geolocation post), and pick its{" "}
            <span className={TERM}>Role</span> (Direct, Indirect, or Context). Clicking{" "}
            <span className={TERM}>Archive</span> opens a Wayback Machine Save Page Now link and a
            paste box for the resulting Wayback, archive.today, or Ghostarchive snapshot URL.
          </li>
          <li>
            <span className={TERM}>Graphic content:</span> open{" "}
            <span className={TERM}>Capture details</span> on a source to turn on{" "}
            <span className={TERM}>Graphic content</span> for footage showing death, injury, or
            human remains.
          </li>
          <li>
            <span className={TERM}>Coordinates and Proof:</span> pin the ground target (not the
            camera position) and attach at least one annotated comparison image. See{" "}
            <Link href={GUIDE_ROUTES.methodology} className={TEXT_LINK}>
              Building a proof
            </Link>{" "}
            and{" "}
            <Link href={`${GUIDE_ROUTES.records}#sources`} className={TEXT_LINK}>
              Sources
            </Link>
            .
          </li>
          <li>
            <span className={TERM}>Publishing checks:</span> clicking{" "}
            <span className={TERM}>Publish geolocation</span> confirms via a second click, or opens
            a confirmation dialog if Vidit detects a matching source, a nearby duplicate, or an
            archive snapshot mismatch.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="statuses" className={SECTION}>
          Statuses and the Drafts queue
        </h2>
        <p className={BODY}>
          Every event carries one status. Imported work from{" "}
          <Link href={GUIDE_ROUTES.import} className={TEXT_LINK}>
            X, Bluesky, OSA, or Assist
          </Link>{" "}
          starts as a draft so you verify it before it counts as a geolocation.
        </p>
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
        <NumberedSteps steps={DRAFT_STEPS} />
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
            <Link href={`${GUIDE_ROUTES.tour}#working-with-others`} className={TEXT_LINK}>
              Approvals and co-geolocators
            </Link>
            ), or export as OSA from the Share menu.
          </li>
        </ul>
      </Card>
    </PageShell>
  );
}
