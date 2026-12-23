import type { Metadata } from "next";
import Link from "next/link";
import { Bot, Crosshair, MapPin, Radar, Search, type LucideIcon } from "lucide-react";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { IconTile } from "@/components/ui/IconTile";
import { NumberedSteps, type NumberedStep } from "@/components/ui/NumberedSteps";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { staticPageMetadata } from "../../_og/metadata";
import { Shot } from "../../_shots/Shot";

// Signed-in guide for the `/assist` web workspace (gated by `proxy.ts` and `guide/layout.tsx`).

const TITLE = "Run Assist on footage";
const DESCRIPTION =
  "Use Vidit Assist from /assist or @ViditBot: import media from supported social links or files, trim clips, set a search area or target point, and review outcomes before publishing.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide/assist",
  title: TITLE,
  description: DESCRIPTION,
});

const SECTION = "text-sm font-medium text-neutral-200 max-sm:scroll-mt-16";
const BODY = "text-sm text-neutral-300 leading-relaxed";
const NOTE = "text-[13px] leading-relaxed text-neutral-400";
const TERM = "text-neutral-100";

const glyph = (Icon: LucideIcon) => <Icon size={13} strokeWidth={1.8} />;

const WORKSPACE_STEPS: NumberedStep[] = [
  {
    title: "Add footage from a post link or upload",
    body: (
      <>
        Open{" "}
        <Link href="/assist" className={TEXT_LINK}>
          Assist
        </Link>{" "}
        from the rail when enabled on your account. Paste a link from X, public Telegram, TikTok, or
        Facebook, or upload a photo or video directly. Use <span className={TERM}>Add post</span> to
        bring in media from additional posts. A run includes all attached photos and one active
        video.
      </>
    ),
  },
  {
    title: "Select shots or trim clips",
    body: (
      <>
        Vidit automatically detects cuts in videos. When a video contains multiple shots, drag
        across the shots you want to investigate or open <span className={TERM}>Edit clips</span> to
        enter exact start and end timestamps. Focusing on one continuous scene produces better
        matches than sending a full compilation.
      </>
    ),
  },
  {
    title: "Add context and an optional location",
    body: (
      <>
        Write what you already know in <span className={TERM}>Context</span> (up to 3,000
        characters): rough region, date, camera facing direction, or visible clues. Open{" "}
        <span className={TERM}>Location</span> when you want to guide the search. Draw a search
        circle or closed polygon for a <span className={TERM}>Geolocate</span> run, or drop a single
        target point to switch to <span className={TERM}>Prove</span> mode and test candidate
        coordinates.
      </>
    ),
  },
  {
    title: "Confirm and review the run",
    body: (
      <>
        Click <span className={TERM}>Start geolocation</span> or{" "}
        <span className={TERM}>Build proof</span> and confirm the media, clips, and remaining daily
        quota. Runs are public as soon as they start, and appear in your profile, the feed, and the
        Assist side rail.
      </>
    ),
  },
];

const OUTCOMES: {
  icon: LucideIcon;
  badge: string;
  title: string;
  note: string;
}[] = [
  {
    icon: MapPin,
    badge: "Place",
    title: "Verified coordinates and proof plate",
    note: "Assist matched fixed landmarks on satellite imagery and composed a visual proof plate. Audit every anchor yourself before publishing it as a geolocation under your name.",
  },
  {
    icon: Radar,
    badge: "Area",
    title: "Narrowed search lead",
    note: "Assist narrowed the footage to a suggested search circle without a confirmed pin. Read the next-check notes and ruled-out places with their observed contradictions, then retry with the preserved circle or finish matching manually.",
  },
  {
    icon: Search,
    badge: "None",
    title: "Inconclusive run",
    note: "The footage lacked enough fixed features or needed narrower context. Retry with tighter clip intervals, a smaller search area, or extra clues in Context.",
  },
];

export default function AssistGuidePage() {
  return (
    <PageShell
      title={TITLE}
      back
      backFallback="/guide"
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
          Assist investigates conflict footage in a sandboxed session, cross-references cartographic
          and satellite imagery, and returns an auditable report. Two modes cover the two main jobs:{" "}
          <span className={TERM}>Geolocate</span> searches for where footage was filmed, and{" "}
          <span className={TERM}>Prove</span> tests a specific coordinate you already suspect.
        </p>
        <p className={NOTE}>
          Every run is public as soon as it starts. Nothing becomes a published geolocation until an
          analyst inspects the evidence and publishes it. When you start a run, its media and
          context are sent to external AI model providers (see the{" "}
          <Link href="/privacy" className={TEXT_LINK}>
            privacy policy
          </Link>
          ).
        </p>
      </Card>

      <Card as="section">
        <h2 id="workspace" className={SECTION}>
          Start a run from /assist
        </h2>
        <p className={NOTE}>
          The first time you open <span className="font-mono text-neutral-200">/assist</span>, an
          interactive four-step walkthrough highlights each section. You can also launch the{" "}
          <Link href="/assist?tour=1" className={TEXT_LINK}>
            interactive tutorial
          </Link>{" "}
          from this page at any time.
        </p>
        <Shot page="assist" id="workspace" />
        <NumberedSteps steps={WORKSPACE_STEPS} />
      </Card>

      <Card as="section">
        <h2 id="outcomes" className={SECTION}>
          Reading a run outcome
        </h2>
        <Shot page="assist" id="run-place" />
        <div className="grid gap-3 sm:grid-cols-3">
          {OUTCOMES.map(({ icon, badge, title, note }) => (
            <div
              key={badge}
              className="rounded-lg border border-neutral-800 bg-neutral-900 p-4 space-y-2"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-sm font-medium text-neutral-100">
                  {glyph(icon)}
                  {title}
                </span>
                <Pill tone={badge === "Place" ? "accent" : "neutral"}>{badge}</Pill>
              </div>
              <p className={NOTE}>{note}</p>
            </div>
          ))}
        </div>
        <p className={NOTE}>
          Treat an Assist run as a research aid, not an authority. Check every landmark against
          satellite imagery before standing behind the coordinates.
        </p>
      </Card>

      <Card as="section">
        <h2 id="bot" className={SECTION}>
          Start a run from X
        </h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <IconTile
            href="/bot#assist"
            icon={glyph(Bot)}
            title="Use @ViditBot commands"
            note="Tag @ViditBot geolocate or @ViditBot prove under footage on X, with optional clip timestamps and notes."
          />
          <IconTile
            href="/guide/submit"
            icon={glyph(Crosshair)}
            title="Publish your geolocation"
            note="Follow the submission checklist once you have verified the coordinates and proof."
          />
        </div>
      </Card>
    </PageShell>
  );
}
