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
    title: "Add footage",
    body: (
      <>
        Open{" "}
        <Link href="/assist" className={TEXT_LINK}>
          Assist
        </Link>{" "}
        and paste a link from X, public Telegram, TikTok, or Facebook, or upload a file. A run
        accepts multiple photos and one active video.
      </>
    ),
  },
  {
    title: "Select shots or trim clips",
    body: (
      <>
        Drag across the detected cuts you want to investigate or open{" "}
        <span className={TERM}>Edit clips</span> for exact timestamps. Focusing on one continuous
        scene works best.
      </>
    ),
  },
  {
    title: "Add context and an optional location",
    body: (
      <>
        Note rough region, date, or direction in <span className={TERM}>Context</span> (up to 3,000
        characters). Open <span className={TERM}>Location</span> to draw a search area (
        <span className={TERM}>Geolocate</span>) or drop a single point to test (
        <span className={TERM}>Prove</span>).
      </>
    ),
  },
  {
    title: "Confirm and review",
    body: (
      <>
        Click <span className={TERM}>Start geolocation</span> or{" "}
        <span className={TERM}>Build proof</span> and confirm your media, clips, and daily quota.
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
    title: "Verified pin and proof plate",
    note: "Fixed landmarks matched satellite imagery. Verify every anchor yourself before publishing.",
  },
  {
    icon: Radar,
    badge: "Area",
    title: "Narrowed search lead",
    note: "Returns a suggested search circle, next-check notes, and ruled-out places so you can retry or finish manually.",
  },
  {
    icon: Search,
    badge: "None",
    title: "Inconclusive",
    note: "Retry with tighter clips, a smaller search area, or extra clues in Context.",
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
          Assist investigates conflict footage against satellite and map imagery in two modes:{" "}
          <span className={TERM}>Geolocate</span> searches for the location, and{" "}
          <span className={TERM}>Prove</span> tests a coordinate you suspect.
        </p>
        <p className={NOTE}>
          Every run is public as soon as it starts, and nothing publishes as a geolocation until you
          review it. Media and context are sent to external AI model providers (see the{" "}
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
          Treat Assist as a research aid, not an authority: check every landmark before publishing.
        </p>
      </Card>

      <Card as="section">
        <h2 id="bot" className={SECTION}>
          Next steps
        </h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <IconTile
            href="/bot#assist"
            icon={glyph(Bot)}
            title="Start from X with @ViditBot"
            note="Tag @ViditBot geolocate or @ViditBot prove under footage on X."
          />
          <IconTile
            href="/guide/submit"
            icon={glyph(Crosshair)}
            title="Publish your geolocation"
            note="Turn verified coordinates and proof into a published event."
          />
        </div>
      </Card>
    </PageShell>
  );
}
