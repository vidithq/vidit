import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import { ExternalLink, FileJson, Upload } from "lucide-react";
import { PublicGuideShell } from "@/components/auth/PublicGuideShell";
import { SignedInOnly } from "@/components/auth/SignedInOnly";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import {
  NumberedSteps,
  STEP_NUMBER,
  type NumberedStep,
} from "@/components/ui/NumberedSteps";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK } from "@/components/ui/styles";
import { IMPORT_ENTRIES, IMPORT_GLYPH } from "@/components/event-form/importEntries";
import { ARCHIVE_EXPORT_STEPS, MAX_UPLOAD_LABEL, X_ARCHIVE_HELP } from "@/lib/archiveExport";
import { GUIDE_ROUTES, submitHref } from "@/lib/routes";
import { staticPageMetadata } from "../_og/metadata";
import { MOCK_ANALYST, MockPost } from "./MockPost";

// Public import guide (see `PUBLIC_PREFIXES` in `proxy.ts`).
// Anchors are contract: `/archive` redirects to `#archive`, the import panels link to `#paste` and
// `#archive`, `/submit?mode=osa` links `#osa`, `/bot` and `bluesky_bot.py` link `#detection`.
// The draft lifecycle lives on `/guide/submit#statuses`.

const TITLE = "Import your work";
const DESCRIPTION =
  "Import geolocations from X, Bluesky, or an OSA file from Azimut. Upload your X archive, paste a post URL, tag @ViditBot, or drop a .osa.zip package.";

export const metadata: Metadata = staticPageMetadata({
  path: "/import",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";
const ENTRY_HEADING = `inline-flex items-center gap-1.5 ${SECTION}`;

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
        and drop the zip on the archive panel. Your browser strips private data
        (DMs, email, phone, and account metadata) before uploading, so only your
        posts and their media leave your device.
      </>
    ),
  },
];

export default function ImportGuidePage() {
  return (
    <PublicGuideShell title={TITLE} column="wide">
      <Card as="section">
        <p className={BODY}>
          Vidit reads geolocations you already publish on X or Bluesky into
          drafts for review, or imports structured OSA packages from tools such
          as Azimut. Social imports work for the X or Bluesky handle linked to
          your account by an administrator.
        </p>
        <h2 className={SECTION}>Four ways in</h2>
        <div className="grid gap-3 sm:grid-cols-2">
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
            note="A .osa.json or .osa.zip package from Azimut or another tool."
          />
        </div>
        <p className={NOTE}>
          Re-running any import is safe: Vidit reuses existing drafts and leaves
          published or closed events unchanged.
          <SignedInOnly>
            {" "}
            Every imported social entry follows the{" "}
            <Link href={`${GUIDE_ROUTES.submit}#statuses`} className={TEXT_LINK}>
              path from draft to geolocation
            </Link>
            .
          </SignedInOnly>
        </p>
      </Card>

      <Card as="section">
        <h2 id="archive" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.archive}
          Upload your X archive
        </h2>
        <p className={BODY}>
          Upload your official X export to recover your past geolocations as
          drafts. This is the only entry that reads your whole history at once
          and stitches full self threads, so a coordinate posted several replies
          down still pairs with the source at the top.
        </p>
        <NumberedSteps steps={EXPORT_STEPS} />
        <p className="text-xs leading-relaxed text-neutral-400">
          The stripped zip must stay under {MAX_UPLOAD_LABEL}. Contact an
          administrator if yours is larger after stripping.{" "}
          <OutboundLink
            href={X_ARCHIVE_HELP}
            className={`inline-flex items-center gap-1 ${TEXT_LINK}`}
          >
            {"X's own guide"}
            <ExternalLink size={12} strokeWidth={2} />
          </OutboundLink>
        </p>
        <p className={NOTE}>
          Archive imports run in the background so you can close the page. Vidit
          emails you the outcome when the job finishes. To resume an interrupted
          import, upload the same zip again.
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
          , pick <span className={TERM}>From a social post</span>, and paste
          the link to one of your own X or Bluesky posts. Vidit creates the
          draft immediately and opens it for review when no warnings apply. For
          third-party footage, use the manual Geolocation form instead.
        </p>
        <p className={NOTE}>
          Warnings and refusals appear on the page with no public reply on X or
          Bluesky, making this the option when you want no public trace.
        </p>
      </Card>

      <Card as="section">
        <h2 id="bot" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.bot}
          Tag @ViditBot on X
        </h2>
        <p className={BODY}>
          Tag @ViditBot on a geolocation post on X and the draft appears on
          Vidit within seconds. The bot answers in the thread with a link to
          your draft.
        </p>
        <p className={NOTE}>
          Read{" "}
          <Link href={GUIDE_ROUTES.bot} className={TEXT_LINK}>
            Use @ViditBot on X
          </Link>{" "}
          for commands, reply formats, and Assist triggers.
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
          , pick <span className={TERM}>OSA file</span>, and upload a{" "}
          <span className="font-mono text-neutral-200">.osa.zip</span> or{" "}
          <span className="font-mono text-neutral-200">.osa.json</span> package
          exported from Azimut or another Open Standard for Analysts (OSA) tool.
          Vidit previews the events, sources, and media in your browser before
          importing so you can review conflicts and missing fields.
        </p>
        <ul className={LIST}>
          <li>
            <span className={TERM}>What carries over:</span> coordinates, event
            dates, titles, proof text and images, source links, archive
            snapshots, and bundled media files from{" "}
            <span className="font-mono">.osa.zip</span> packages.
          </li>
          <li>
            <span className={TERM}>Round-trip export:</span> every published
            geolocation, source, and case on Vidit exports back to OSA JSON or
            OSA ZIP from its Share menu.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="detection" className={SECTION}>
          What makes a draft
        </h2>
        <p className={BODY}>
          One detection engine sits behind every social entry, so you do not
          need a special post format. Two conditions apply: the post comes from
          your linked X or Bluesky handle (reposts and retweets do not count),
          and it carries a coordinate in its text or in your own post it
          directly replies to. A coordinate appearing only in a quoted post does
          not count. One exception reads further: a reply that says nothing but{" "}
          <span className={TERM}>@ViditBot</span> climbs up to three of your own
          parent posts to find the coordinate.
        </p>
        <h3 className={SECTION}>What the draft carries</h3>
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
            <span className={TERM}>Coordinates:</span> decimal pairs
            (48.012345, 37.802411), hemisphere letters (33.1°N 35.5°E, N48.0123
            E37.8024), DMS (48°00&apos;45&quot;N 37°48&apos;08&quot;E), or a
            Google Maps @lat,lng link. Text inside an image is not read. A post
            with several coordinates creates one draft each.
          </li>
          <li>
            <span className={TERM}>Source:</span> a quote outranks links. Links
            to your own post, bare X profile links, and Google Maps links never
            count. Multiple candidate links each become a source to keep or drop
            at review. When an X post links a single Telegram, TikTok, Facebook,
            or Bluesky post, that post becomes the primary source and the X post
            stays as a second source.
          </li>
          <li>
            <span className={TERM}>Context links:</span> links to satellite
            imagery or map tools (Google Earth, Copernicus Browser, Sentinel
            Hub, NASA FIRMS, NASA Worldview, Esri Wayback, EarthExplorer),
            gazetteers, Wikipedia, or GoFundMe become context sources rather
            than footage.
          </li>
          <li>
            <span className={TERM}>Media:</span> with no quote, the source
            post&apos;s media fills the slot, then your thread&apos;s first own
            video.
          </li>
          <li>
            <span className={TERM}>Title and Proof:</span> titles trim to 120
            characters (with no qualifying line, type one at review). Shortened
            links in proof text expand back automatically.
          </li>
        </ul>
      </Card>
    </PublicGuideShell>
  );
}
