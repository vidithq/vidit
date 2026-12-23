import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import { ExternalLink, FileJson, Upload } from "lucide-react";
import { TEXT_LINK } from "@/components/ui/styles";
import { SignedInOnly } from "@/components/auth/SignedInOnly";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import {
  NumberedSteps,
  STEP_NUMBER,
  type NumberedStep,
} from "@/components/ui/NumberedSteps";
import { MOCK_ANALYST, MockPost } from "./MockPost";
import { ARCHIVE_EXPORT_STEPS, MAX_UPLOAD_LABEL, X_ARCHIVE_HELP } from "@/lib/archiveExport";
import { IMPORT_ENTRIES, IMPORT_GLYPH } from "@/components/event-form/importEntries";
import { submitHref } from "@/lib/routes";
import { staticPageMetadata } from "../_og/metadata";
import { Shot } from "../_shots/Shot";

// The one import guide, public (see `PUBLIC_PREFIXES` in `proxy.ts`). One detection engine reads every social entry, so the
// conditions are stated once under "What makes a draft" and each entry section holds only what differs. The
// detection lifecycle lives on `/guide/tour#statuses`, the mechanism in `docs/ingestion.md`.
// Anchors are contract: `/archive` redirects to `#archive`, the import panels link to `#paste` and
// `#archive`, `/guide/tour` links `#detection`, `#osa`, and the three social entries, and `/bot`
// links `#detection`. Keep the heading ids. The bot has its own guide on `/bot`; `#bot` holds the pointer to it.

const TITLE = "Import your work";
const DESCRIPTION =
  "Import geolocations from X, Bluesky, or an OSA file from Azimut. Tag @ViditBot, paste a post URL, upload your X archive, or drop a .osa.zip package.";

export const metadata: Metadata = staticPageMetadata({
  path: "/import",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1 pl-4 ${NOTE}`;

const CARRIES: NumberedStep[] = [
  { title: "Coordinates", body: "Any usual format (decimal, DMS, or a Google Maps link)." },
  { title: "Source", body: "The post you quote, or a single footage link." },
  { title: "Source file", body: "The footage attached to the quoted post." },
  { title: "Title", body: "The first line with more than coordinates and links." },
  { title: "Proof", body: "Your text as written, and your photos as proof images." },
];

function Marked({ n, children }: { n: number; children: ReactNode }) {
  return (
    <span className="flex items-start gap-2">
      <span className={STEP_NUMBER}>{n}</span>
      <span className="min-w-0">{children}</span>
    </span>
  );
}

// The X-side export steps are shared with the import panel on `/submit`; only the closing step differs.
const EXPORT_STEPS: NumberedStep[] = [
  ...ARCHIVE_EXPORT_STEPS,
  {
    icon: Upload,
    title: "Upload it on Vidit",
    body: (
      <>
        Open{" "}
        <Link href={submitHref("bulk")} className={TEXT_LINK}>
          Submit
        </Link>{" "}
        and drop the zip on the archive panel. Your browser strips the zip
        before uploading it, which reduces the upload size.
      </>
    ),
  },
];

// Section heading with its entry's glyph, matching the chooser tile.
const ENTRY_HEADING = `inline-flex items-center gap-1.5 ${SECTION}`;

export default function ImportGuidePage() {
  return (
    <PageShell title={TITLE} column="wide" back backFallback="/about">
      <Card as="section">
        <p className={BODY}>
          Vidit reads the geolocations you already publish on X or Bluesky and
          creates a draft for each one, or imports structured OSA packages from
          tools like Azimut. One detection engine sits behind every social
          entry, so a post reads the same whichever you use. There is no format
          to learn: write your post as you always do.
        </p>
        <h2 id="detection" className={SECTION}>
          What makes a draft
        </h2>
        <p className={BODY}>
          Two conditions, the same for every social entry. The post is yours: it
          comes from the X or Bluesky handle linked to your Vidit account, and a
          repost or retweet does not count. It carries a coordinate: anywhere in
          its text, or in the text of your own post it directly replies to. A
          coordinate that appears only in a post you quote does not count. One
          exception reads further: a reply that says nothing but @ViditBot
          points at the thread above it, so the bot climbs your own posts, up to
          three, until it finds the one carrying the coordinate.
        </p>
        <h2 className={SECTION}>What the draft carries</h2>
        <figure className="grid items-start gap-4 sm:grid-cols-2">
          <MockPost
            {...MOCK_ANALYST}
            quoted={{
              handle: "@frontlinefootage",
              text: <Marked n={2}>Drone strike on a vehicle depot</Marked>,
              media: { kind: "video", label: <Marked n={3}>the footage</Marked> },
            }}
          >
            <Marked n={1}>48.123456, 37.654321</Marked>
            <Marked n={4}>Strike on the vehicle depot</Marked>
            <Marked n={5}>The hangar roof and the tree line match the footage.</Marked>
          </MockPost>
          <figcaption>
            <NumberedSteps steps={CARRIES} />
          </figcaption>
        </figure>
        <h3 className={SECTION}>If a draft looks wrong</h3>
        <ul className={LIST}>
          <li>
            <span className="text-neutral-100">Coordinates:</span> decimal
            pairs (48.012345, 37.802411), a hemisphere letter (33.1°N 35.5°E,
            N48.0123 E37.8024), DMS (48°00&apos;45&quot;N 37°48&apos;08&quot;E)
            or a Google Maps @lat,lng link. Text inside an image is not read.
          </li>
          <li>
            <span className="text-neutral-100">Source:</span> a quote outranks
            links. A link to your own post, an X link naming no post and a
            Google Maps link never count. With several candidate links, each
becomes a source of its own, and you move or drop them at review.
            An X post is dated from its link alone. When the X post you name
            links a single Telegram, TikTok, Facebook or Bluesky post, that post is the
            source and the X post stays as a second source.
          </li>
          <li>
            <span className="text-neutral-100">Context links:</span> a link to
            satellite imagery or a map tool (Google Earth, Copernicus Browser,
            Sentinel Hub, NASA FIRMS, NASA Worldview, Esri Wayback,
            EarthExplorer), a gazetteer, Wikipedia or GoFundMe never counts as
            footage. It becomes a context source, so it never leaves the source
            ambiguous.
          </li>
          <li>
            <span className="text-neutral-100">Media:</span> with no quote, the
            source post&apos;s media fills the slot, then your thread&apos;s
            first own video.
          </li>
          <li>
            <span className="text-neutral-100">Title:</span> cut at 120
            characters. With no qualifying line, you type one at review.
          </li>
          <li>
            <span className="text-neutral-100">Proof:</span> shortened links are
            expanded back, and you edit the text at review.
          </li>
        </ul>
        <p className={NOTE}>
          <SignedInOnly>
            A draft then follows the{" "}
            <Link href="/guide/tour#statuses" className={TEXT_LINK}>
              path from draft to geolocation
            </Link>
            .{" "}
          </SignedInOnly>
          A post carrying several coordinates makes one draft each,
          sharing every other field. Importing the same geolocation again reuses
          the first draft, and one you already published or discarded stays
          as it is, so re-running an import is always safe.
        </p>
        <h2 className={SECTION}>Four ways in</h2>
        <Shot page="import" id="submit-modes">
          <p className={NOTE}>Tagging @ViditBot needs no form: you tag it on X.</p>
        </Shot>
        <div className="grid gap-4 sm:grid-cols-2">
          {IMPORT_ENTRIES.map(({ anchor, title, when }) => (
            <IconTile
              key={anchor}
              href={`#${anchor}`}
              icon={IMPORT_GLYPH[anchor]}
              title={title}
              note={when}
            />
          ))}
          <IconTile
            href="#osa"
            icon={<FileJson size={13} strokeWidth={1.8} />}
            title="Import an OSA file"
            note="An OSA JSON or ZIP exported from Azimut or another tool."
          />
        </div>
      </Card>

      <Card as="section">
        <h2 id="archive" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.archive}
          Upload your X archive
        </h2>
        <p className={BODY}>
          Upload your official X export and every geolocation you already
          published comes back as a draft. This is the only entry that reads
          your whole history at once, and the only entry that stitches full self
          threads, so a coordinate you posted three replies down still lands
          beside the source you posted at the top.
        </p>
        <NumberedSteps steps={EXPORT_STEPS} />
        <p className="text-xs leading-relaxed text-neutral-400">
          The stripped zip must stay under {MAX_UPLOAD_LABEL}. Contact us if
          yours is larger after stripping.{" "}
          <OutboundLink
            href={X_ARCHIVE_HELP}
            className={`inline-flex items-center gap-1 ${TEXT_LINK}`}
          >
            {"X's own guide"}
            <ExternalLink size={12} strokeWidth={2} />
          </OutboundLink>
        </p>
        <p className={NOTE}>
          An export runs as a background job, so you can close the page. Vidit
          emails you the outcome when it finishes: how many drafts were
          created, updated and skipped, and how many need a source or carry
          several coordinates. To resume an import that failed, upload the same
          export again.
        </p>
      </Card>

      <Card as="section">
        <h2 id="paste" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.paste}
          Paste a post URL on Vidit
        </h2>
        <p className={BODY}>
          Open{" "}
          <Link href={submitHref("xpost")} className={TEXT_LINK}>
            Submit
          </Link>
          , pick <span className="text-neutral-100">From a social post</span>{" "}
          and paste the link to one of your own X or Bluesky posts. The draft is
          created while you wait; the review opens on it when nothing needs your
          attention, otherwise the page tells you what does. For a third
          party&apos;s footage, use the plain submit form with a source URL.
        </p>
        <p className={NOTE}>
          Warnings and refusals are shown on the page rather than on X or
          Bluesky, and nothing is posted under your handle, so this is the way
          in when you do not want a public trace.
        </p>
      </Card>

      <Card as="section">
        <h2 id="osa" className={ENTRY_HEADING}>
          <FileJson size={13} strokeWidth={1.8} />
          Import an OSA file
        </h2>
        <p className={BODY}>
          Open{" "}
          <Link href={submitHref("osa")} className={TEXT_LINK}>
            Submit
          </Link>
          , pick <span className="text-neutral-100">OSA file</span>, and upload
          a <span className="font-mono text-neutral-200">.osa.zip</span> or{" "}
          <span className="font-mono text-neutral-200">.osa.json</span> package
          exported from Azimut or another Open Standard for Analysts (OSA) tool.
          Vidit previews the events, sources, and media in your browser before
          importing so you can review conflicts and missing fields.
        </p>
        <ul className={LIST}>
          <li>
            <span className="text-neutral-100">What carries over:</span>{" "}
            coordinates, event dates, titles, proof text and images, source
            links, archive snapshots, and bundled media files from{" "}
            <span className="font-mono">.osa.zip</span> packages.
          </li>
          <li>
            <span className="text-neutral-100">Round-trip export:</span> every
            published geolocation, source, and case on Vidit exports back to OSA
            JSON or OSA ZIP from its Share menu.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="bot" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.bot}
          Tag @ViditBot on X
        </h2>
        <p className={BODY}>
          Tag @ViditBot on a geolocation post and the draft appears on Vidit
          within seconds. You do not leave your feed and you retype nothing. The
          bot answers in the thread with a link to your draft.
        </p>
        <p className={NOTE}>
          <Link href="/bot" className={TEXT_LINK}>
            The bot guide
          </Link>{" "}
          shows the post formats, the replies and the Assist commands.
        </p>
      </Card>
    </PageShell>
  );
}
