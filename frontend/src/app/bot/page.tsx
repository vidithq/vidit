import type { Metadata } from "next";
import Link from "next/link";
import { Crosshair } from "lucide-react";
import { TEXT_LINK } from "@/components/ui/styles";
import { SignedInOnly } from "@/components/auth/SignedInOnly";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile, TILE, TILE_TITLE } from "@/components/ui/IconTile";
import { IMPORT_GLYPH } from "@/components/event-form/importEntries";
import {
  MOCK_ANALYST,
  MOCK_BOT,
  MockPost,
  MockPostLink,
} from "../import/MockPost";
import { staticPageMetadata } from "../_og/metadata";

// The bot guide, public (see `PUBLIC_PREFIXES` in `proxy.ts`): the bot's X bio, pinned post and
// failure reply send readers here. What makes a draft lives on `/import#detection`, the mechanism
// in `docs/ingestion.md`.

const TITLE = "Use @ViditBot on X";
const DESCRIPTION =
  "Tag @ViditBot on X to import a geolocation you published as a draft, or to start an Assist run on the footage of a post. The bot answers in the thread with a link.";

export const metadata: Metadata = staticPageMetadata({
  path: "/bot",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";
const ENTRY_HEADING = `inline-flex items-center gap-1.5 ${SECTION}`;

const MOCK_FOOTAGE = {
  name: "frontlinefootage",
  handle: "@frontlinefootage",
  avatar: "bg-neutral-700",
} as const;

const ASSIST_GLYPH = <Crosshair size={13} strokeWidth={1.8} />;

export default function BotGuidePage() {
  return (
    <PageShell title={TITLE} back backFallback="/about">
      <Card as="section">
        <p className={BODY}>
          @ViditBot is the Vidit account you tag on X. It imports a geolocation
          you published as a draft, and it starts an Assist run on the footage
          of a post. You stay in your feed, and the bot answers in the thread
          with a link.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          <IconTile
            href="#import"
            icon={IMPORT_GLYPH.bot}
            title="Import a geolocation"
            note="Tag the bot on your own post."
          />
          <IconTile
            href="#assist"
            icon={ASSIST_GLYPH}
            title="Start an Assist run"
            note="Tag the bot under any footage."
          />
        </div>
        <h2 id="account" className={SECTION}>
          Before you tag
        </h2>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Linked handle:</span> the bot works for the
            X handle linked to your Vidit account. A handle with no account gets
            one reply that says where to ask for one.
          </li>
          <li>
            <span className={TERM}>Public posts:</span> the bot reads public
            posts only, so a tag from a protected account does nothing.
          </li>
          <li>
            <span className={TERM}>A typed tag:</span> replying to a post that
            tagged the bot does not tag it again. X carries the mentions over
            into your reply, and the bot reads only the tag you type after your
            own words.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="import" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.bot}
          Import a geolocation
        </h2>
        <p className={BODY}>
          Tag @ViditBot on a geolocation post and the draft appears on Vidit
          within seconds. The post is yours and carries a coordinate.{" "}
          <Link href="/import#detection" className={TEXT_LINK}>
            What makes a draft
          </Link>{" "}
          lists what the bot reads and how it picks the source.
        </p>
        <div className={TILE}>
          <h3 className={TILE_TITLE}>Your post, then your own reply</h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            Post the geolocation, then reply to yourself with the source and the
            tag. The bot reads both posts as one, and the draft is filed under
            the first of them, so tagging either one imports the same
            geolocation once. This is also how you import a post you published
            earlier. The coordinate, the source link and the tag can also sit on
            one post.
          </p>
          <div className="space-y-3 sm:max-w-md">
            <MockPost {...MOCK_ANALYST}>
              {
                "Strike on the vehicle depot\n48.123456, 37.654321\nSmoke plume matches the skyline."
              }
            </MockPost>
            <div className="pl-6">
              <MockPost
                {...MOCK_ANALYST}
                replyingTo={MOCK_ANALYST.handle}
                media={{
                  kind: "video",
                  label: "the re-uploaded footage video (source)",
                }}
              >
                <MockPostLink>tiktok.com/@warfootage/video/7</MockPostLink>
                {"\n"}
                <MockPostLink>{MOCK_BOT.handle}</MockPostLink>
              </MockPost>
            </div>
          </div>
        </div>
        <p className={NOTE}>
          The bot answers with a link to your draft and with what to fix at
          review.
        </p>
        <div className="sm:max-w-md">
          <MockPost {...MOCK_BOT} replyingTo={MOCK_ANALYST.handle}>
            {"✅ 1 draft saved\n"}
            <MockPostLink>…/events/94183d44</MockPostLink>
          </MockPost>
        </div>
      </Card>

      <Card as="section">
        <h2 id="assist" className={ENTRY_HEADING}>
          {ASSIST_GLYPH}
          Start an Assist run
        </h2>
        <p className={BODY}>
          When Assist shows in your sidebar, the bot starts a run on the footage
          of a post, yours or anyone&apos;s. The run is public as soon as it
          starts. Nothing is published as a geolocation until you review it.
          <SignedInOnly>
            {" "}
            To start a run from the web workspace instead, read the{" "}
            <Link href="/guide/assist" className={TEXT_LINK}>
              Assist guide
            </Link>
            .
          </SignedInOnly>
        </p>
        <ul className={LIST}>
          <li>
            <span className={TERM}>@ViditBot</span> alone, in a reply to
            someone else&apos;s post, starts a geolocation run: Assist looks
            for the place the footage shows. Type nothing else in the reply.
          </li>
          <li>
            <span className={TERM}>@ViditBot geolocate</span> does the same
            anywhere else: in a quote, on your own post, with video timestamps,
            or with a note.
          </li>
          <li>
            <span className={TERM}>@ViditBot prove 48.123456, 37.654321</span>{" "}
            starts a proof run for that coordinate. The first coordinate after
            the command is the target. You can also include video timestamps
            and a note.
          </li>
        </ul>
        <div className={TILE}>
          <h3 className={TILE_TITLE}>Reply under the footage</h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            The bot takes the first of these that carries a photo or a video:
            the post you quote, the post you reply to or the post it quotes,
            then your own post. A video outranks a photo.
          </p>
          <div className="space-y-3 sm:max-w-md">
            <MockPost
              {...MOCK_FOOTAGE}
              media={{ kind: "video", label: "the footage" }}
            >
              Drone strike on a vehicle depot
            </MockPost>
            <div className="pl-6">
              <MockPost {...MOCK_ANALYST} replyingTo={MOCK_FOOTAGE.handle}>
                <MockPostLink>{MOCK_BOT.handle}</MockPostLink>
              </MockPost>
            </div>
          </div>
        </div>
        <div className={TILE}>
          <h3 id="clips" className={TILE_TITLE}>
            Select clips
          </h3>
          <p className={`mt-1.5 mb-3 ${NOTE}`}>
            For compilations or long videos, add one or more clips as{" "}
            <span className={TERM}>MM:SS-MM:SS</span> after geolocate or prove
            (for example <span className={TERM}>0:12-0:24</span> or{" "}
            <span className={TERM}>0:12-0:24, 0:40-0:52</span>). Written forms
            such as <span className={TERM}>between 0:12 and 0:24</span> or{" "}
            <span className={TERM}>from 0:12 to 0:24</span> also work.
          </p>
          <p className={`mb-4 ${NOTE}`}>
            The bot trims the video to those clips and starts the run
            directly. Any other text in the same reply reaches the run as your
            note.
          </p>
          <div className="space-y-3 sm:max-w-md">
            <MockPost {...MOCK_ANALYST} replyingTo={MOCK_FOOTAGE.handle}>
              <MockPostLink>{MOCK_BOT.handle}</MockPostLink>
              {
                " geolocate 0:12-0:24, 0:40-0:52 eastern rail yard, camera faces north"
              }
            </MockPost>
            <div className="pl-6">
              <MockPost {...MOCK_BOT} replyingTo={MOCK_ANALYST.handle}>
                {"✅ Public geolocation run started (0:12 -> 0:24, 0:40 -> 0:52)\n"}
                <MockPostLink>…/assist/3f2a9c1e</MockPostLink>
              </MockPost>
            </div>
          </div>
          <p className={`mt-3 ${NOTE}`}>
            Times of day followed by UTC, local, am, or pm stay in your note
            and do not trim the video.
          </p>
        </div>
        <div className={TILE}>
          <h3 id="note" className={TILE_TITLE}>
            Add what you know
          </h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            Text after geolocate or prove reaches the run as your note, with
            the text of the footage post: a date, a direction, a rough location.
            The run also gets the text of the posts that the footage post quotes
            or links. The whole context holds 3,000 characters, with your note
            kept in full first. A tag with a note or timestamps needs the
            command, since a reply with other text and no command is read as an
            import.
          </p>
          <div className="sm:max-w-md">
            <MockPost {...MOCK_ANALYST} replyingTo={MOCK_FOOTAGE.handle}>
              <MockPostLink>{MOCK_BOT.handle}</MockPostLink>
              {" geolocate east of the rail yard, camera faces north"}
            </MockPost>
          </div>
        </div>
        <p className={NOTE}>
          The bot answers with a link to the run. When a video holds several
          shots and you gave no timestamps, no run starts: the bot answers with
          a link to the Assist form with your note prefilled, where you pick
          the shots visually.
        </p>
        <div className="sm:max-w-md">
          <MockPost {...MOCK_BOT} replyingTo={MOCK_ANALYST.handle}>
            {"✅ Public geolocation run started\n"}
            <MockPostLink>…/assist/3f2a9c1e</MockPostLink>
          </MockPost>
        </div>
      </Card>

      <Card as="section">
        <h2 id="replies" className={SECTION}>
          What the bot replies
        </h2>
        <ul className={LIST}>
          <li>
            <span className={TERM}>1 draft saved:</span> the draft is on
            Vidit, at the link. Each warning line names what to fix at review:
            an empty source, several coordinates, a missing footage file or
            post date, or media already on Vidit.
          </li>
          <li>
            <span className={TERM}>1 draft updated:</span> you tagged a
            post you edited, and its open draft took the changes.
          </li>
          <li>
            <span className={TERM}>Nothing saved:</span> nothing was
            imported. The next line names why, such as Terms of Service you
            have not accepted yet, and the link opens this guide.
          </li>
          <li>
            <span className={TERM}>
              No Vidit account linked to this handle:
            </span>{" "}
            the next line names the account to message to ask for one.
          </li>
          <li>
            <span className={TERM}>
              Public geolocation run started, Public proof run started:
            </span>{" "}
            the run is on Vidit, at the link, and everyone can read it. When
            you gave timestamps, the status line lists the clips.
          </li>
          <li>
            <span className={TERM}>Several shots detected:</span> no timestamps
            were given on a multi-shot video. Open the link to pick the shots on
            the Assist form, with your note prefilled.
          </li>
          <li>
            <span className={TERM}>Assist run not started:</span> the next
            line names why: no photo or video, no coordinate after prove,
            invalid or out-of-range timestamps, timestamps on a photo, a run
            already in progress, or a limit reached. The link opens this guide.
          </li>
        </ul>
        <p className={NOTE}>
          Replies are capped per hour, so a burst of tags still creates every
          draft while some of them go unanswered. A tag that changes nothing
          gets no reply: the draft is already there as it is, or you published
          or discarded it.
        </p>
      </Card>
    </PageShell>
  );
}
