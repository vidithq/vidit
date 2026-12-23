import type { Metadata } from "next";
import Link from "next/link";
import { Bot, Crosshair, type LucideIcon } from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { NumberedSteps } from "@/components/ui/NumberedSteps";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { GUIDE_ROUTES } from "@/lib/routes";
import { staticPageMetadata } from "../../_og/metadata";

// Signed-in guide for the `/assist` workspace and run outcomes (`proxy.ts` and `guide/layout.tsx`).
// Section ids (`#overview`, `#workspace`, `#outcomes`, `#bot`) are contract.

const TITLE = "Run Assist on footage";
const DESCRIPTION =
  "Use Vidit Assist from /assist or @ViditBot: import media from X, public Telegram, TikTok, or Facebook posts, select video shots, set a search area or target location, and review outcomes before publishing.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/assist",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const LIST = `list-disc space-y-1.5 pl-4 ${NOTE}`;
const TERM = "text-neutral-100";

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const WORKSPACE_STEPS = [
  {
    title: "Import a public post link",
    body: "Paste a link from X, public Telegram, TikTok, or Facebook and click Import. Use Add post to include additional posts from the same scene. Local file uploads are not accepted on Assist.",
  },
  {
    title: "Focus multi-shot videos",
    body: "For videos with multiple cuts, click or drag across the shots showing the scene to geolocate. Open Edit clips for exact timestamps, or Capture frame to add a sharp still.",
  },
  {
    title: "Add Context and Location",
    body: "Post text fills Context automatically (up to 3,000 characters). Open Location to draw a Polygon or Radius for Geolocate, or switch to Target location to drop a point for Build proof.",
  },
  {
    title: "Confirm and monitor",
    body: "Click Start geolocation or Build proof to check media, clips, and remaining quota. Most runs finish in 4 to 8 minutes, and you can cancel an active run from its page.",
  },
];

const OUTCOMES: {
  badge: string;
  accent?: boolean;
  title: string;
  note: string;
}[] = [
  {
    badge: "Place found / Verified",
    accent: true,
    title: "Matched location and visual proof",
    note: "Shows the proof figure, summary, and coordinates. Authors see Create draft (or Review draft once created); other signed-in analysts see Open in Submit. Everyone signed in can Download .osa.zip.",
  },
  {
    badge: "Search lead",
    title: "Suggested search area",
    note: "Returns search notes, a next-check hint, a suggested search circle, and considered or ruled-out candidates. Click Retry with this area to narrow further.",
  },
  {
    badge: "Unverified",
    title: "Unverified location or proof",
    note: "Shows candidate coordinates or ruled-out spots without a confirmed visual proof. Click Retry proof only when offered, or Retry with adjusted target in Build proof mode.",
  },
  {
    badge: "Not found",
    title: "No confirmed match",
    note: "Lists search notes, ruled-out candidates, and proposed landmarks. Click Try again with tighter clips, a smaller search area, or extra clues in Context.",
  },
];

export default function AssistGuidePage() {
  return (
    <PageShell
      title={TITLE}
      column="wide"
      back
      backFallback={GUIDE_ROUTES.hub}
      actions={
        <Link href="/assist?tour=1" className={buttonClasses("secondary")}>
          <ActionIcon action="play" />
          Interactive tutorial
        </Link>
      }
    >
      <Card as="section">
        <h2 id="overview" className={SECTION}>
          What Assist does
        </h2>
        <p className={BODY}>
          Assist investigates conflict footage against satellite and map imagery in two modes:{" "}
          <span className={TERM}>Geolocate</span> searches for the location, and{" "}
          <span className={TERM}>Build proof</span> tests a target coordinate you already suspect.
        </p>
        <Callout>
          <span className="font-medium text-neutral-100">Public immediately:</span> every Assist run
          is public as soon as it starts, and its media and context notes are sent to external AI
          model providers (see the{" "}
          <Link href="/privacy" className={TEXT_LINK}>
            privacy policy
          </Link>
          ). Do not submit unpublished, private, or sensitive material.
        </Callout>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Daily quota:</span> the right rail on{" "}
            <Link href="/assist" className={TEXT_LINK}>
              /assist
            </Link>{" "}
            tracks your remaining <span className={TERM}>Geolocate</span> and{" "}
            <span className={TERM}>Build proof</span> runs. Quotas reset daily at 00:00 UTC.
          </li>
          <li>
            <span className={TERM}>Runtime:</span> runs typically take 4 to 8 minutes. Nothing
            publishes as a geolocation until an analyst reviews and publishes it.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="workspace" className={SECTION}>
          Start a run from /assist
        </h2>
        <p className={BODY}>
          Open{" "}
          <Link href="/assist" className={TEXT_LINK}>
            Assist
          </Link>{" "}
          from the rail when enabled on your account.
        </p>
        <NumberedSteps steps={WORKSPACE_STEPS} />
      </Card>

      <Card as="section">
        <h2 id="outcomes" className={SECTION}>
          Reading a run page
        </h2>
        <p className={BODY}>
          The status badge and next actions sit at the top of the run page, right under the title.
          Active runs show <span className={TERM}>Queued</span> or{" "}
          <span className={TERM}>Running</span> with live steps; stopped runs show{" "}
          <span className={TERM}>Failed</span> or <span className={TERM}>Cancelled</span> with{" "}
          <span className={TERM}>Try again</span>.
        </p>
        <dl className="grid gap-x-8 gap-y-5 border-t border-neutral-800 pt-4 sm:grid-cols-2">
          {OUTCOMES.map(({ badge, accent, title, note }) => (
            <div key={badge} className="space-y-1.5">
              <dt className="flex flex-wrap items-center gap-2">
                <Pill tone={accent ? "accent" : "neutral"}>{badge}</Pill>
                <span className="text-sm font-medium text-neutral-100">{title}</span>
              </dt>
              <dd className={NOTE}>{note}</dd>
            </div>
          ))}
        </dl>
        <ul className={LIST}>
          <li>
            <span className={TERM}>Candidate locations:</span> runs list{" "}
            <span className={TERM}>Ruled out</span> places with rejection reasons,{" "}
            <span className={TERM}>Candidates considered</span> or{" "}
            <span className={TERM}>Unverified location</span> coordinates, and{" "}
            <span className={TERM}>Proposed landmarks</span> when relevant.
          </li>
          <li>
            <span className={TERM}>Always audit first:</span> treat Assist as a research aid, not
            an authority. Check every landmark against satellite imagery before publishing under
            your name.
          </li>
        </ul>
      </Card>

      <Card as="section">
        <h2 id="bot" className={SECTION}>
          Next steps
        </h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <IconTile
            href={`${GUIDE_ROUTES.bot}#assist`}
            icon={glyph(Bot)}
            title="Start from X with @ViditBot"
            note="Tag @ViditBot geolocate or @ViditBot prove under footage on X."
          />
          <IconTile
            href={GUIDE_ROUTES.submit}
            icon={glyph(Crosshair)}
            title="Publish and review drafts"
            note="Turn verified coordinates and proof into a published event."
          />
        </div>
      </Card>
    </PageShell>
  );
}
