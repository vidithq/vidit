import type { Metadata } from "next";
import Link from "next/link";
import { Crosshair } from "lucide-react";
import { PublicGuideShell } from "@/components/auth/PublicGuideShell";
import { SignedInOnly } from "@/components/auth/SignedInOnly";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { TILE, TILE_TITLE } from "@/components/ui/IconTile";
import { TEXT_LINK } from "@/components/ui/styles";
import { IMPORT_GLYPH } from "@/components/event-form/importEntries";
import { GUIDE_ROUTES } from "@/lib/routes";
import {
  MOCK_ANALYST,
  MOCK_BOT,
  MockPost,
  MockPostLink,
} from "../import/MockPost";
import { staticPageMetadata } from "../_og/metadata";

// Public bot guide (see `PUBLIC_PREFIXES` in `proxy.ts`): the bot's X bio, pinned post, and
// failure reply send readers here. What makes a draft lives on `/import#detection`.

const TITLE = "Use @ViditBot on X";
const DESCRIPTION =
  "Tag @ViditBot on X to import a geolocation you published as a draft, or to start an Assist run on the footage of a post. The bot answers in the thread with a link.";

export const metadata: Metadata = staticPageMetadata({
  path: "/bot",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";
const ENTRY_HEADING = `inline-flex items-center gap-1.5 ${SECTION}`;

const MOCK_FOOTAGE = {
  name: "frontlinefootage",
  handle: "@frontlinefootage",
  avatar: "bg-neutral-700",
} as const;

const ASSIST_GLYPH = <Crosshair size={13} strokeWidth={1.8} />;

const COMMANDS = [
  {
    command: "@ViditBot",
    where: "On your own geolocation post (or your reply to it)",
    anchor: "#import",
    linkLabel: "Imports a draft",
    tail: " on Vidit.",
  },
  {
    command: "@ViditBot",
    where: "Alone in a reply to someone else's post",
    anchor: "#assist",
    linkLabel: "Starts a public Assist run",
    tail: " on the footage.",
  },
  {
    command: "@ViditBot geolocate [clips] [note]",
    where: "Any reply, quote, or own post",
    anchor: "#assist",
    linkLabel: "Starts a public Assist run",
    tail: " with optional clips and note.",
  },
  {
    command: "@ViditBot prove <lat, lng> [clips] [note]",
    where: "Any reply, quote, or own post",
    anchor: "#assist",
    linkLabel: "Starts a public proof run",
    tail: " targeting those coordinates.",
  },
] as const;

export default function BotGuidePage() {
  return (
    <PublicGuideShell title={TITLE} column="wide">
      <Card as="section">
        <p className={BODY}>
          Tag @ViditBot on X from your feed. The bot answers in the thread with
          a link to your draft or Assist run.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-neutral-800 text-neutral-400">
                <th className="py-2 pr-4 font-medium">Command</th>
                <th className="py-2 pr-4 font-medium">Where to post</th>
                <th className="py-2 font-medium">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-800/70">
              {COMMANDS.map(({ command, where, anchor, linkLabel, tail }) => (
                <tr key={`${command}-${where}`}>
                  <td className="py-2 pr-4 align-top font-mono text-xs text-neutral-100 whitespace-nowrap">
                    {command}
                  </td>
                  <td className="py-2 pr-4 align-top text-neutral-300">{where}</td>
                  <td className="py-2 align-top text-neutral-400">
                    <Link href={anchor} className={TEXT_LINK}>
                      {linkLabel}
                    </Link>
                    {tail}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Callout>
          <span className="font-medium text-neutral-100">Always include the command with extra text:</span>{" "}
          a reply with extra text and no command (such as{" "}
          <span className="font-mono text-xs text-neutral-100">@ViditBot check north</span>) is read
          as an import, not an Assist run. Use{" "}
          <span className="font-mono text-xs text-neutral-100">@ViditBot geolocate</span> or{" "}
          <span className="font-mono text-xs text-neutral-100">@ViditBot prove</span> whenever you
          add timestamps or a note.
        </Callout>
        <h2 id="account" className={SECTION}>
          Before you tag
        </h2>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Linked handle:</span> works for the X handle
            linked to your Vidit account by an administrator. An unlinked handle
            receives one reply naming where to request an account. Where Bluesky
            bot mentions are enabled, mentioning the bot from a linked Bluesky
            handle imports drafts the same way.
          </li>
          <li>
            <span className={TERM}>Public posts:</span> protected accounts are
            ignored.
          </li>
          <li>
            <span className={TERM}>A typed tag:</span> replying to a post that
            tagged the bot does not tag it again; type{" "}
            <span className={TERM}>@ViditBot</span> in your own words.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="import" className={ENTRY_HEADING}>
          {IMPORT_GLYPH.bot}
          Import a geolocation
        </h2>
        <p className={BODY}>
          The post must be yours and carry a coordinate.{" "}
          <Link href={`${GUIDE_ROUTES.import}#detection`} className={TEXT_LINK}>
            What makes a draft
          </Link>{" "}
          lists what the bot reads and how it picks the source.
        </p>
        <div className={TILE}>
          <h3 className={TILE_TITLE}>Your post, then your own reply</h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            Post the geolocation, then reply to yourself with the source and the
            tag. The bot reads both posts as one and files the draft under the
            first, so tagging an older post in a reply works too. Coordinate,
            source link, and tag can also sit in one post.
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
          Available when Assist is enabled on your account. Runs are public as
          soon as they start and never publish automatically.
          <SignedInOnly>
            {" "}
            See the{" "}
            <Link href={GUIDE_ROUTES.assist} className={TEXT_LINK}>
              Assist guide
            </Link>{" "}
            for the web workspace and outcomes.
          </SignedInOnly>
        </p>
        <div className={TILE}>
          <h3 className={TILE_TITLE}>Reply under the footage</h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            The bot picks the first post carrying media: the post you quote, the
            post you reply to or the post it quotes, then your own post. Video
            outranks photo.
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
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            For compilations or long videos, add clips as{" "}
            <span className={TERM}>MM:SS-MM:SS</span> after geolocate or prove
            (for example <span className={TERM}>0:12-0:24, 0:40-0:52</span>, or{" "}
            <span className={TERM}>from 0:12 to 0:24</span>). Times of day with
            UTC, local, am, or pm stay in your note and do not trim the video.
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
        </div>
        <div className={TILE}>
          <h3 id="note" className={TILE_TITLE}>
            Add what you know
          </h3>
          <p className={`mt-1.5 mb-4 ${NOTE}`}>
            Text after geolocate or prove reaches the run as your note, together
            with the text of the footage post and any posts it quotes or links
            (3,000 characters total, keeping your note in full first).
          </p>
          <div className="sm:max-w-md">
            <MockPost {...MOCK_ANALYST} replyingTo={MOCK_FOOTAGE.handle}>
              <MockPostLink>{MOCK_BOT.handle}</MockPostLink>
              {" geolocate east of the rail yard, camera faces north"}
            </MockPost>
          </div>
        </div>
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
            <span className={TERM}>1 draft saved:</span> links to the draft and
            lists any warning to fix at review (empty source, multiple
            coordinates, missing footage or post date, duplicate media).
          </li>
          <li>
            <span className={TERM}>1 draft updated:</span> an edited post
            updated its open draft.
          </li>
          <li>
            <span className={TERM}>Already published on Vidit:</span> links to
            the existing published event when the post matches a geolocation
            already published on Vidit.
          </li>
          <li>
            <span className={TERM}>Nothing saved:</span> names why (for example,
            unaccepted Terms of Service) and links to this guide.
          </li>
          <li>
            <span className={TERM}>No Vidit account linked to this handle:</span>{" "}
            names the account to message to request one.
          </li>
          <li>
            <span className={TERM}>
              Public geolocation run started / Public proof run started:
            </span>{" "}
            links to the live public run (listing selected clips when given).
          </li>
          <li>
            <span className={TERM}>Several shots detected:</span> multi-shot
            video with no timestamps; open the link to pick shots on the Assist
            form with your note prefilled.
          </li>
          <li>
            <span className={TERM}>Assist run not started:</span> names why (no
            media, missing coordinate after prove, invalid timestamps, active
            run in progress, or quota reached).
          </li>
        </ul>
        <p className={NOTE}>
          Replies are rate-limited per hour, so bursts still create every draft
          even if some tags go unanswered. Other no-op tags get no reply.
        </p>
      </Card>
    </PublicGuideShell>
  );
}
